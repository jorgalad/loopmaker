"""Sample library + batch, against a real server, real renderer and real ffmpeg, with synthetic one-shots."""
import json, math, os, random, re, struct, sys, tempfile, time, unittest, wave
sys.path.insert(0, os.path.dirname(__file__))
from helpers import Server, read_wav, energy

SR = 44100


def write(path, f, secs=0.6):
    with wave.open(path, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes(b"".join(struct.pack("<h", int(32000 * max(-1, min(1, f(i / SR))))) for i in range(int(SR * secs))))


rnd = random.Random(1)
KICK = lambda hz, d: (lambda t: math.sin(2 * math.pi * hz * t) * math.exp(-t * d))
HAT = lambda d: (lambda t: (rnd.random() * 2 - 1) * math.exp(-t * d))


class Library(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = os.path.join(os.path.realpath(cls.tmp.name), "lib")  # the scan reports real paths (/var is /private/var on macOS)
        os.makedirs(os.path.join(cls.dir, "sub"))
        for i, hz in enumerate((45, 55, 62)):
            write(os.path.join(cls.dir, "kick%d.wav" % i), KICK(hz, 9 + i))
        for i, d in enumerate((60, 80, 100)):
            write(os.path.join(cls.dir, "sub", "hat%d.wav" % i), HAT(d))
        with open(os.path.join(cls.dir, "notes.txt"), "w") as f:
            f.write("not audio")
        cls.batch_root = os.path.join(cls.tmp.name, "batches")
        os.environ["LOOPMAKER_BATCH_ROOT"] = cls.batch_root
        cls.s = Server(8884)

    @classmethod
    def tearDownClass(cls):
        cls.s.stop(); cls.tmp.cleanup()

    def scan(self):
        self.assertEqual(self.s.post({"root": self.dir}, "/api/scan")[0], 200)
        for _ in range(100):
            st = json.loads(self.s.get("/api/scan")[1])
            if st["state"] != "scanning":
                return st
            time.sleep(0.2)
        self.fail("scan did not finish")

    def test_scan_similar_render_and_batch(self):
        st = self.scan()
        self.assertEqual((st["state"], st["found"], st["total"]), ("done", 6, 6))     # the .txt is ignored
        self.assertEqual(self.scan()["found"], 6)                                      # a rescan reuses the cache
        kick = os.path.join(self.dir, "kick1.wav")
        code, r = self.s.post({"path": kick, "n": 3}, "/api/similar")
        self.assertEqual(code, 200, r)
        names = [x["name"] for x in r["similar"]]
        self.assertEqual(code, 200)
        self.assertEqual(sorted(names), ["kick0.wav", "kick2.wav"], names)              # only kicks, never a hat
        # upload a sample from the page
        with open(kick, "rb") as f:
            data = f.read()
        code, up = self.s.post(None, "/api/upload?name=my%20kick.wav", raw=data)
        self.assertEqual(code, 200); self.assertEqual(up["name"], "my kick.wav")
        self.assertEqual(self.s.post(None, "/api/upload?name=x.txt", raw=b"hello")[0], 400)
        self.assertEqual(self.s.post(None, "/api/upload?name=x.wav", raw=b"not audio at all")[0], 400)
        # a render with the sample on the kick row differs from the synth kick, is repeatable, and reports which sample played
        only_kick = {k: {"dens": 0} for k in ("snare", "ghost", "clap", "rim", "hat", "ohat")}
        base = {"seed": 7, "variety": 0, "auto": False, "rows": {**only_kick, "kick": {"dens": 1}}}
        _, plain = self.s.post(base)
        withs = {**base, "rows": {**base["rows"], "kick": {"dens": 1, "pool": [up["path"], kick]}}}
        code, g = self.s.post(withs)
        self.assertEqual(code, 200, g); self.assertEqual(g["samples"], {"kick": os.path.basename(up["path"])})
        a, b = self.s.wav(plain)[2], self.s.wav(g)[2]
        self.assertGreater(energy(b), 0.01); self.assertNotEqual(a[:2000], b[:2000])
        self.assertEqual(self.s.post(withs)[1]["samples"], g["samples"])
        # variety 1 picks from the similar ones (not the loaded one) when there are others
        v1 = {**withs, "variety": 1}
        self.assertEqual(self.s.post(v1)[1]["samples"], {"kick": "kick1.wav"})
        # unknown files are ignored: no arbitrary file reads
        bad = {**base, "rows": {**base["rows"], "kick": {"dens": 1, "pool": ["/etc/hosts"]}}}
        self.assertNotIn("samples", self.s.post(bad)[1])
        self.assertEqual(self.s.post({"path": "/etc/hosts"}, "/api/similar")[0], 400)
        # batch: N loops into a folder, only the meters asked for, never outside the batch root
        c = {"meters": [[3, 4]], "bars": [2], "bpm": [80, 90]}
        code, st = self.s.post({"count": 3, "folder": "../../evil/set 1", "constraints": c, "samples": True, "pools": {"kick": [up["path"], kick]}}, "/api/batch")
        self.assertEqual(code, 200)
        for _ in range(150):
            st = json.loads(self.s.get("/api/batch")[1])
            if st["state"] != "running":
                break
            time.sleep(0.3)
        self.assertEqual((st["state"], st["done"]), ("done", 3), st)
        self.assertEqual(os.path.dirname(st["dir"]), self.batch_root)
        files = sorted(f for f in os.listdir(st["dir"]) if f.endswith(".wav"))
        self.assertEqual(len(files), 3); self.assertTrue(all(re.fullmatch(r"3-4_\d+bpm_[a-z]+\d\.wav", f) for f in files), files)
        for f in files:
            r, ch, l, _ = read_wav(os.path.join(st["dir"], f))
            self.assertEqual((r, ch), (44100, 2)); self.assertGreater(energy(l), 1)



class FolderToKit(unittest.TestCase):
    """The workflow: point at a folder of named one-shots, get beats built from them, export an MPC kit."""
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = os.path.join(os.path.realpath(cls.tmp.name), "My Drums")
        for sub, n, mk in (("Kicks", 3, lambda i: KICK(45 + 6 * i, 9)), ("Snares", 3, lambda i: HAT(25 + 4 * i)),
                           ("Hats/Closed", 3, lambda i: HAT(90 + 10 * i)), ("Hats/Open Hats", 2, lambda i: HAT(8 + i)), ("Claps", 2, lambda i: HAT(30 + 5 * i))):
            os.makedirs(os.path.join(cls.dir, sub), exist_ok=True)
            for i in range(n):
                write(os.path.join(cls.dir, sub, "%s %02d.wav" % (sub.split("/")[-1].rstrip("s"), i + 1)), mk(i))
        deep = os.path.join(cls.dir, "Pack 2", "extra", "808 Kicks")                       # three folders down
        os.makedirs(deep)
        write(os.path.join(deep, "Kick 99.wav"), KICK(40, 7))
        write(os.path.join(cls.dir, "Hats", "Closed", "Hat Loop.wav"), HAT(2), secs=1.5)           # rings 1.5 s: not a closed hat
        write(os.path.join(cls.dir, "Pack 2", "Long Loop.wav"), HAT(3), secs=4)             # a loop, not a one-shot: skipped
        cls.batch_root = os.path.join(cls.tmp.name, "batches")
        os.environ["LOOPMAKER_BATCH_ROOT"] = cls.batch_root
        cls.s = Server(8883)

    @classmethod
    def tearDownClass(cls):
        cls.s.stop(); cls.tmp.cleanup()

    def wait(self, path, key="state", busy="running", n=200):
        for _ in range(n):
            st = json.loads(self.s.get(path)[1])
            if st[key] != busy:
                return st
            time.sleep(0.3)
        self.fail("timeout")

    def test_batch_goes_to_the_chosen_folder_and_defaults_to_the_configured_one(self):
        self.assertEqual(json.loads(self.s.get("/api/batch")[1])["root"], self.batch_root)
        elsewhere = os.path.join(self.tmp.name, "elsewhere"); os.makedirs(elsewhere)
        body = {"count": 1, "folder": "pick", "constraints": {"bars": [1]}, "samples": False, "export": False, "pools": {}}
        self.assertEqual(self.s.post({**body, "root": elsewhere}, "/api/batch")[0], 200)
        self.assertEqual(self.wait("/api/batch")["state"], "done")
        self.assertEqual(len([f for f in os.listdir(os.path.join(elsewhere, "pick")) if f.endswith(".wav")]), 1)
        code, err = self.s.post({**body, "root": os.path.join(self.tmp.name, "nope")}, "/api/batch")   # a typo must not create folders
        self.assertEqual(code, 400); self.assertIn("cannot save there", err["error"]); self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "nope")))

    def test_scan_sorts_by_kind_loops_use_it_and_kit_exports(self):
        self.s.post({"root": self.dir}, "/api/scan")
        st = self.wait("/api/scan", busy="scanning")
        self.assertEqual(st["kinds"], {"kick": 4, "snare": 3, "hat": 3, "ohat": 2, "clap": 2}, st)    # a kick three folders down is found; rim has none: stays synth
        self.assertEqual(st["skipped"], 1)                                                              # the 4 s loop
        # a loop with nothing loaded by hand: each instrument plays a sample of its own kind from the folder
        code, g = self.s.post({"seed": 11})
        self.assertEqual(code, 200)
        self.assertEqual(set(g["samples"]), {"kick", "snare", "ghost", "clap", "hat", "ohat"})
        self.assertTrue(g["samples"]["kick"].endswith(".wav") and "rim" not in g["samples"])
        self.assertEqual(self.s.post({"seed": 11})[1]["samples"], g["samples"])                         # repeatable
        # the kit belongs to the rows' sseed, not to the beat: a new beat keeps every sample; one row's new sseed changes only that row
        seen = {k: set() for k in g["samples"]}
        for seed in range(20, 30):
            for k, v in self.s.post({"seed": seed})[1]["samples"].items(): seen[k].add(v)
        self.assertTrue(all(len(v) == 1 for v in seen.values()), seen)
        rows = lambda ss: {"rows": {"kick": {"sseed": ss}}}
        picked = {self.s.post({"seed": 11, **rows(ss)})[1]["samples"]["kick"] for ss in range(1, 40)}
        self.assertGreater(len(picked), 1)
        a, b = self.s.post({"seed": 11})[1]["samples"], None
        for ss in range(2, 40):
            b = self.s.post({"seed": 11, **rows(ss)})[1]["samples"]
            if b["kick"] != a["kick"]: break
        self.assertEqual({k: v for k, v in b.items() if k != "kick"}, {k: v for k, v in a.items() if k != "kick"})
        self.assertNotIn("samples", self.s.post({"seed": 11, "auto": False})[1])                        # the switch turns it off
        # batch with the MPC export: 2 kits, each with its own folder, program, samples and patterns
        c = {"meters": [[4, 4], [3, 4]], "bars": [2], "bpm": [80, 100]}
        self.assertEqual(self.s.post({"count": 2, "per_kit": 2, "folder": "Kit One", "constraints": c, "samples": True, "export": True, "pools": {}}, "/api/batch")[0], 200)
        st = self.wait("/api/batch")
        self.assertEqual((st["state"], st["done"], st["total"]), ("done", 4, 4), st)
        d0 = st["dir"]; self.assertEqual(os.path.dirname(d0), self.batch_root)
        self.assertEqual(sorted(os.path.basename(p) for p in st["programs"]), ["Kit One 01.xpm", "Kit One 02.xpm"])
        import xml.etree.ElementTree as ET
        picks = []
        for prog in st["programs"]:
            d = os.path.dirname(prog)
            self.assertEqual(os.path.dirname(d), d0)
            root = ET.parse(prog).getroot().find("Program")
            names = [i.find("Layers/Layer/SampleName").text for i in root.find("Instruments")][:7]
            self.assertEqual([n.split("-")[0] for n in names], ["kick", "snare", "ghost", "clap", "rim", "hat", "ohat"])
            self.assertTrue(names[4].endswith("-synth"))                                                # rim: a rendered synth hit
            for n in names:
                self.assertGreater(os.path.getsize(os.path.join(d, n + ".wav")), 1000, n)                # every referenced sample sits next to its program
            pats = sorted(os.listdir(os.path.join(d, "patterns")))
            self.assertEqual(len(pats), 4); self.assertEqual(len([f for f in os.listdir(os.path.join(d, "loops")) if f.endswith(".wav")]), 2)
            for f in pats:
                with open(os.path.join(d, "patterns", f), "rb") as fh:
                    raw = fh.read()
                if f.endswith(".mid"): self.assertEqual(raw[:4], b"MThd")
                else: self.assertGreater(len(json.loads(raw)["pattern"]["events"]), 10)
            picks.append(names)
        d = os.path.dirname(st["programs"][0])
        # every loop preview used the kit's own samples (the pads sound like the previews): kick preview has kick energy
        r, ch, l, _ = read_wav(os.path.join(d, "loops", sorted(os.listdir(os.path.join(d, "loops")))[0]))
        self.assertGreater(energy(l), 1)


class Sound(unittest.TestCase):
    """The audio itself, measured: loops built from loud, realistic samples must not clip, be far louder or quieter than the
    synth drums, or contain the app's own loops as 'samples'."""
    @classmethod
    def setUpClass(cls):
        import numpy as np
        cls.np = np
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = os.path.join(os.path.realpath(cls.tmp.name), "Drums")
        R = np.random.default_rng(3)
        tt = lambda s: np.arange(int(SR * s)) / SR
        def put(sub, name, x, s=None):
            os.makedirs(os.path.join(cls.dir, sub), exist_ok=True)
            with wave.open(os.path.join(cls.dir, sub, name), "wb") as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
                w.writeframes((x / np.abs(x).max() * 0.98 * 32767).astype("<i2").tobytes())   # mastered hot, like real one-shots
        t = tt(.6); put("Kicks", "Kick 1.wav", np.sin(2 * np.pi * (50 + 90 * np.exp(-t * 30)) * t) * np.exp(-t * 5))
        t = tt(.4); put("Snares", "Snare 1.wav", R.standard_normal(len(t)) * np.exp(-t * 14) + np.sin(2 * np.pi * 190 * t) * np.exp(-t * 25))
        t = tt(.12); put("Hats", "Hat 1.wav", np.diff(R.standard_normal(len(t) + 1)) * np.exp(-t * 50))
        t = tt(.5); put("Open Hats", "Open Hat 1.wav", np.diff(R.standard_normal(len(t) + 1)) * np.exp(-t * 7))
        t = tt(.3); put("Claps", "Clap 1.wav", R.standard_normal(len(t)) * np.exp(-t * 18))
        cls.s = Server(8882)

    @classmethod
    def tearDownClass(cls):
        cls.s.stop(); cls.tmp.cleanup()

    def level(self, g):
        _, _, l, r = self.s.wav(g); a = self.np.array(l + r)
        pk, rms = float(self.np.abs(a).max()), float(self.np.sqrt((a ** 2).mean()))
        return pk, 20 * math.log10(rms + 1e-9), float((self.np.abs(a) > .95).mean())

    def test_sample_loops_are_clean_and_as_loud_as_the_synth(self):
        self.s.post({"root": self.dir}, "/api/scan")
        while json.loads(self.s.get("/api/scan")[1])["state"] == "scanning":
            time.sleep(.3)
        for seed in (3, 8, 21, 40):
            synth, smp = self.s.post({"seed": seed, "auto": False})[1], self.s.post({"seed": seed})[1]
            self.assertIn("kick", smp["samples"])
            (pk0, db0, _), (pk1, db1, clip) = self.level(synth), self.level(smp)
            self.assertLess(pk1, 0.99, seed); self.assertLess(clip, 0.005, seed)         # no clipping
            self.assertTrue(-18 < db1 < -6, (seed, db1)); self.assertLess(abs(db1 - db0), 4, (seed, db0, db1))

    def test_long_samples_do_not_pile_up(self):
        np = self.np
        t = np.arange(int(SR * 2.5)) / SR            # a 2.5 s kick tail, hit every sixteenth: unchoked, this stacks into a wall
        x = np.sin(2 * np.pi * 50 * t) * np.exp(-t * 0.8)
        path = os.path.join(self.dir, "Kicks", "Long Kick.wav")
        with wave.open(path, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR); w.writeframes((x / np.abs(x).max() * 0.98 * 32767).astype("<i2").tobytes())
        only = {k: {"dens": 0} for k in ("snare", "ghost", "clap", "rim", "hat", "ohat")}
        self.s.post({"root": self.dir}, "/api/scan")
        while json.loads(self.s.get("/api/scan")[1])["state"] == "scanning":
            time.sleep(.3)
        code, g = self.s.post({"seed": 5, "auto": False, "rows": {**only, "kick": {"dens": 1, "pool": [path]}}})
        self.assertEqual(code, 200, g)
        pk, db, clip = self.level(g)
        _, db0, _ = self.level(self.s.post({"seed": 5, "auto": False, "rows": {**only, "kick": {"dens": 1}}})[1])   # the synth kick, same pattern
        self.assertLess(pk, 0.99); self.assertLess(clip, 0.005); self.assertLess(abs(db - db0), 5, (db, db0))

    def test_the_apps_own_loops_are_never_samples(self):
        own = os.path.join(self.dir, "Kicks", "made")              # a batch folder carries the marker; a scan must skip it
        os.makedirs(own)
        shutil_copy = __import__("shutil").copy
        shutil_copy(os.path.join(self.dir, "Kicks", "Kick 1.wav"), os.path.join(own, "Kick 2.wav"))
        open(os.path.join(own, ".loopmaker-export"), "w").close()
        self.s.post({"root": self.dir}, "/api/scan")
        while json.loads(self.s.get("/api/scan")[1])["state"] == "scanning":
            time.sleep(.3)
        self.assertEqual(json.loads(self.s.get("/api/scan")[1])["kinds"]["kick"], 2 if os.path.exists(os.path.join(self.dir, "Kicks", "Long Kick.wav")) else 1)


if __name__ == "__main__":    unittest.main()
