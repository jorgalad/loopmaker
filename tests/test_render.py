"""The numpy renderer on its own: pitch glide, determinism, sample choke, ceiling, length."""
import os, sys, tempfile, unittest, wave
import numpy as np
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import render

KIT = {"kick": 50.0, "snare": 185.0, "hat": 1.0, "tight": 0.5, "snap": 0.6, "comp": 0.5, "drive": 0.2,
       "rows": {k: (1.0, 1.0, 0.6) for k in ("kick", "snare", "ghost", "clap", "rim", "hat", "ohat")}}


def wav(path):
    with wave.open(path) as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (2, 2, 44100)
        return np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(float).reshape(-1, 2).T / 32768


class Render(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.p = os.path.join(self.tmp.name, "x.wav")

    def tearDown(self):
        self.tmp.cleanup()

    def go(self, events, kit=KIT):
        render.render(self.p, events, kit); return wav(self.p)

    def test_kick_glides_down_to_its_pitch(self):
        x = self.go([(0.0, ":kick", 0.9, 0.5)]).mean(0)
        down = np.where(np.diff(np.sign(x[:6000])) < 0)[0]
        f = 44100 / np.diff(down)
        self.assertGreater(f[0], 2 * f[-1]); self.assertAlmostEqual(f[-1], 50, delta=4)

    def test_same_input_same_bytes_and_pan_and_length(self):
        ev = [(0.0, ":snare", 0.8, 0.0), (0.5, ":hat", 0.8, 1.0)]
        a = self.go(ev); b = self.go(ev)
        self.assertTrue((a == b).all())
        self.assertGreater(abs(a[0, :4000]).max(), 10 * abs(a[1, :4000]).max())          # first hit hard left
        self.assertGreater(abs(a[1, 22050 + 500:30000]).max(), 10 * abs(a[0, 22050 + 500:30000]).max())   # second hard right
        self.assertGreaterEqual(a.shape[1], 22050 + int(0.05 * 44100))                        # length = end of the last hit

    def test_never_clips_even_when_driven_hard(self):
        ev = [(i * 0.01, ":kick", 1.5, 0.5) for i in range(40)] + [(0.2, ":clap", 1.5, 0.5)]
        x = self.go(ev, {**KIT, "comp": 1.0, "drive": 1.0})
        self.assertLessEqual(abs(x).max(), 0.97 + 1e-3)

    def test_sample_plays_and_is_choked(self):
        sp = os.path.join(self.tmp.name, "s.wav")
        with wave.open(sp, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(44100)
            w.writeframes((np.full(44100, 8000)).astype("<i2").tobytes())              # one second of DC: easy to see where it stops
        x = self.go([(0.0, ":kick", 0.5, 0.5, 0.1)], {**KIT, "samples": {"kick": sp}, "comp": 0.0, "drive": 0.0}).mean(0)
        self.assertGreater(abs(x[1000]), 0.1)
        self.assertLess(abs(x[-1]), 0.01); self.assertGreater(abs(x[-400]), 0.05)           # faded out at the cut, not before
        self.assertEqual(len(x), int(0.1 * 44100))

    def test_every_voice_makes_sound(self):
        for k in KIT["rows"]:
            x = self.go([(0.0, ":" + k, 0.9, 0.5)])
            self.assertGreater(np.sqrt((x ** 2).mean()), 0.001, k)
        with self.assertRaises(ValueError):
            self.go([(0.0, ":cowbell", 0.9, 0.5)])


if __name__ == "__main__":
    unittest.main()
