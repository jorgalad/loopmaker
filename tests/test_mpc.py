"""Folder classification and the MPC files (xpm, mid, mpcpattern), parsed back the way an MPC would read them."""
import copy, json, os, struct, sys, tempfile, unittest, wave
import xml.etree.ElementTree as ET
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import gen, mpc, samples


class Classify(unittest.TestCase):
    def test_names_and_folders(self):
        cases = {"/lib/Kicks/BD_01.wav": "kick", "/lib/x/Snare Tight 3.wav": "snare", "/lib/808/hihat_closed.wav": "hat",
                 "/lib/OH_open.wav": "ohat", "/lib/Hats/Open Hat 2.wav": "ohat", "/lib/Hats/CH 4.wav": None, "/lib/Claps/clap-9.wav": "clap",
                 "/lib/Percs/Rimshot 2.wav": "snare", "/lib/side stick.wav": "rim", "/lib/Drums/Kick/a.wav": "kick", "/lib/pad_warm.wav": None}
        for path, want in cases.items():
            self.assertEqual(samples.kind_by_name(path), want, path)

    def test_by_sound_when_names_say_nothing(self):
        import numpy as np
        sr = 22050; t = np.arange(int(sr * .5)) / sr; rng = np.random.default_rng(0)
        kick = np.sin(2 * np.pi * 55 * t) * np.exp(-t * 9)
        hat = rng.standard_normal(len(t)) * np.exp(-t * 60)
        ohat = rng.standard_normal(len(t)) * np.exp(-t * 6)
        hp = lambda x: np.diff(x, prepend=0)
        self.assertEqual(samples.kind_by_sound(samples.features(kick.astype("f4"))), "kick")
        self.assertEqual(samples.kind_by_sound(samples.features(hp(hp(hat)).astype("f4"))), "hat")
        self.assertEqual(samples.kind_by_sound(samples.features(hp(hp(ohat)).astype("f4"))), "ohat")


class Files(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.dir = self.tmp.name
        p = copy.deepcopy(gen.DEFAULTS); p.update(num=3, den=4, bars=2, bpm=90)
        self.g, self.p = gen.generate(4, p), p

    def tearDown(self):
        self.tmp.cleanup()

    def wav(self, name, n=4410):
        path = os.path.join(self.dir, name)
        with wave.open(path, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(44100); w.writeframes(b"\x01\x00" * n)
        return path

    def test_program_xpm(self):
        wavs = {k: (self.wav("src-%s.wav" % k), "My %s" % k) for k in ("kick", "snare", "hat")}
        out = os.path.join(self.dir, "kit"); os.makedirs(out)
        path = mpc.write_program(out, "Test Kit", wavs)
        root = ET.parse(path).getroot()                                         # well-formed XML
        prog = root.find("Program"); self.assertEqual(prog.get("type"), "Drum"); self.assertEqual(prog.findtext("ProgramName"), "Test Kit")
        ins = prog.find("Instruments").findall("Instrument"); self.assertEqual(len(ins), 128)
        by = {i.get("number"): i.find("Layers/Layer") for i in ins}
        self.assertEqual(by["1"].findtext("SampleName"), "kick-My kick"); self.assertEqual(by["1"].findtext("SliceEnd"), "4409")
        self.assertEqual(by["3"].findtext("SampleName"), "")                     # ghost: no sample, an empty pad
        for k in ("kick", "snare", "hat"):                                      # every named sample sits next to the program
            self.assertTrue(os.path.exists(os.path.join(out, "%s-My %s.wav" % (k, k))))
        notes = {n.get("number"): n.findtext("Note") for n in prog.find("PadNoteMap")}
        self.assertEqual((notes["1"], notes["7"], notes["128"]), ("36", "42", "163"))
        self.assertEqual({i.get("number"): i.findtext("MuteGroup") for i in ins if i.findtext("MuteGroup") != "0"}, {"6": "1", "7": "1"})

    def test_midi_roundtrip(self):
        h = mpc.hits(self.g, 90); data = mpc.midi_file(h, 90, 3, 4, mpc.loop_ticks(self.g, 3, 4))
        self.assertEqual(data[:4], b"MThd"); self.assertEqual(struct.unpack(">HHH", data[8:14]), (0, 1, 960))
        trk = data[14:]; self.assertEqual(trk[:4], b"MTrk")
        body, i, tick, ons, end = trk[8:8 + struct.unpack(">I", trk[4:8])[0]], 0, 0, [], 0
        status = None
        while i < len(body):
            d = 0
            while True:
                b = body[i]; i += 1; d = d << 7 | b & 0x7F
                if not b & 0x80: break
            tick += d
            if body[i] == 0xFF:
                ln = body[i + 2]; kind = body[i + 1]; meta = body[i + 3:i + 3 + ln]; i += 3 + ln
                if kind == 0x51: self.assertEqual(int.from_bytes(meta, "big"), round(60e6 / 90))
                if kind == 0x58: self.assertEqual(tuple(meta[:2]), (3, 2))
                if kind == 0x2F: end = tick
            else:
                status, note, vel = body[i:i + 3]; i += 3
                if status == 0x99: ons.append((tick, note, vel))
        self.assertEqual(len(ons), len(h)); self.assertTrue(all(36 <= n <= 42 and 1 <= v <= 127 for _, n, v in ons))
        self.assertEqual(end, 2 * 3 * 960)                                      # 2 bars of 3/4 = the loop length

    def test_mpcpattern_json(self):
        h = mpc.hits(self.g, 90); text = mpc.mpcpattern(h)
        d = json.loads(text); ev = d["pattern"]["events"]
        self.assertEqual([e["type"] for e in ev[:3]], [1, 1, 1]); notes = [e for e in ev if e["type"] == 2]
        self.assertEqual(len(notes), len(h)); self.assertTrue(all(0 < float(e["2"]) <= 1 and e["len"] == mpc.HIT_LEN for e in notes))
        self.assertIn('"length": 9223372036854775807', text); self.assertIn("\r\n", text)
        self.assertEqual([e["time"] for e in notes], sorted(e["time"] for e in notes))


class Prepare(unittest.TestCase):
    def test_concurrent_prepare_of_one_sample(self):
        import numpy as np, threading
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "k.wav")
            with wave.open(src, "wb") as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(44100)
                w.writeframes((np.sin(np.arange(20000) / 20) * 20000).astype("<i2").tobytes())
            errs, outs = [], []
            def go():
                try: outs.append(samples.prepare(src, 0, 0.5, os.path.join(d, "p")))
                except Exception as e: errs.append(e)
            ts = [threading.Thread(target=go) for _ in range(8)]
            [x.start() for x in ts]; [x.join() for x in ts]
            self.assertEqual(errs, []); self.assertEqual(len(set(outs)), 1)
            self.assertEqual(os.listdir(os.path.join(d, "p")), [os.path.basename(outs[0])])   # no stray .part files


if __name__ == "__main__":
    unittest.main()
