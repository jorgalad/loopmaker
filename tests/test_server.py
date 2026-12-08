"""End to end: real server, real WAV files."""
import concurrent.futures as cf, math, os, signal, socket, time, unittest

from helpers import Server, energy

PORT = 18791
srv = None
KINDS = ("kick", "snare", "ghost", "clap", "rim", "hat", "ohat")


def setUpModule():
    global srv
    srv = Server(PORT)


def tearDownModule():
    srv.stop()


def solo(kind, **f):
    """rows body where only `kind` plays (every note), flat level, centred unless f says otherwise."""
    rows = {k: {"dens": 0} for k in KINDS}
    rows[kind] = {"dens": 1, "vrange": 0, "prange": 0, **f}
    return {"rows": rows}


def loop(seed, **body):
    code, g = srv.post({"seed": seed, **body})
    assert code == 200, g
    return g


def audio(g):
    rate, ch, l, r = srv.wav(g)
    return l, r


def peak_rms(g):
    l, r = audio(g)
    pk = max(max(map(abs, l)), max(map(abs, r)))
    return pk, math.sqrt((energy(l) + energy(r)) / (2 * len(l)))


def hf_ratio(x):
    """Share of energy in the first difference: a cheap brightness measure."""
    d = [b - a for a, b in zip(x, x[1:])]
    return energy(d) / max(energy(x), 1e-12)


class Basics(unittest.TestCase):
    def test_page_served(self):
        code, body, hdr = srv.get("/")
        self.assertEqual(code, 200)
        self.assertIn(b"Loopmaker", body)

    def test_source_and_dirs_not_served(self):
        for path in ("/server.py", "/gen.py", "/render.py", "/tests/helpers.py", "/.work/", "/out/", "/out",
                     "/out/../server.py", "/out/%2e%2e/server.py", "/out/..%2fserver.py", "/%2e%2e/server.py", "/nope"):
            code, body, _ = srv.get(path)
            self.assertIn(code, (301, 400, 403, 404), path)
            self.assertNotIn(b"subprocess", body, path)

    def test_misc_routes(self):
        self.assertEqual(srv.get("/out/none.wav")[0], 404)
        self.assertEqual(srv.post({}, path="/api/other")[0], 404)


class Rendering(unittest.TestCase):
    def test_default_loop_is_valid_loud_stereo(self):
        g = loop(1)
        rate, ch, l, r = srv.wav(g)
        self.assertEqual((rate, ch), (44100, 2))
        self.assertTrue(g["length"] * rate * .9 < len(l) < (g["length"] + 2) * rate)
        pk, rms = peak_rms(g)
        self.assertTrue(.5 < pk <= 1.0, pk)
        self.assertGreater(rms, .12)            # clearly louder than the old tame mix (rms ~.17 incl. quiet loops)
        self.assertEqual(srv.get(g["url"])[0], 200)
        self.assertEqual(g["steps"], 32)

    def test_cache_and_distinct_settings(self):
        a, b = loop(11), loop(11)
        self.assertEqual(a["url"], b["url"])
        path = os.path.join(srv.out, os.path.basename(a["url"]))
        m = os.stat(path).st_mtime_ns
        time.sleep(.05)
        loop(11)
        self.assertEqual(os.stat(path).st_mtime_ns, m)
        urls = {a["url"]}
        patches = [{"bpm": 90}, {"loose": .9}, {"swing": .4}, {"kick": 60}, {"snare": 250}, {"hatlen": 2}, {"var": .9},
                   {"comp": .1}, {"drive": .9}, {"snap": .1}, {"tight": .9}, {"num": 5}, {"den": 8}, {"bars": 1},
                   solo("hat"), {"rows": {"hat": {"vol": .5}}}, {"rows": {"hat": {"pan": .1}}}, {"rows": {"hat": {"vseed": 7}}},
                   {"rows": {"hat": {"prange": .9}}}, {"edits": {"hat": [["add", 1]]}}]
        for patch in patches:
            urls.add(loop(11, **patch)["url"])
        self.assertEqual(len(urls), len(patches) + 1)
        self.assertEqual([f for f in os.listdir(srv.out) if f.endswith((".part", ".dry"))], [])

    def test_no_seed_gives_new_loops(self):
        self.assertGreater(len({srv.post({})[1]["seed"] for _ in range(4)}), 1)

    def test_empty_score_is_silent(self):
        g = loop(3, rows={k: {"dens": 0} for k in KINDS})
        self.assertEqual(g["events"], [])
        l, r = audio(g)
        self.assertLess(max(map(abs, l + r), default=0), .01)

    def test_volume_is_real_gain(self):
        # with the master compressor off, level maps straight to amplitude
        q, f = (loop(4, comp=0, drive=0, **solo("kick", vol=v)) for v in (.25, 1.0))
        self.assertAlmostEqual(math.sqrt(energy(audio(q)[0]) / energy(audio(f)[0])), .25, delta=.04)

    def test_hits_land_on_time(self):
        g = loop(8, loose=0, swing=0, **solo("kick"))
        rate = 44100
        i0 = int(g["events"][0][0] * rate)
        l = audio(g)[0]
        self.assertGreater(energy(l, i0, i0 + 300), 20 * (energy(l, max(0, i0 - 300), i0) + 1e-9))

    def test_tempo_and_meters_set_length(self):
        for num, den, bars, bar16 in ((5, 4, 2, 20), (6, 8, 2, 12), (7, 8, 1, 14), (3, 4, 2, 12), (9, 8, 1, 18), (4, 4, 4, 16)):
            g = loop(6, num=num, den=den, bars=bars, bpm=100)
            self.assertEqual((g["num"], g["den"], g["steps"]), (num, den, bar16 * bars))
            self.assertAlmostEqual(g["length"], bar16 * bars * 60 / 100 / 4)
            l = audio(g)[0]
            self.assertTrue(g["length"] * 44100 * .9 < len(l) < (g["length"] + 2) * 44100, (num, den))
            self.assertTrue(g["events"])


class Sound(unittest.TestCase):
    """The controls must do audible, measurable things."""

    def test_compression_lowers_crest_factor_and_raises_loudness(self):
        for seed in (1, 2, 3):
            off, on = loop(seed, comp=0, drive=0), loop(seed, comp=1, drive=0)
            (po, ro), (pn, rn) = peak_rms(off), peak_rms(on)
            self.assertLess(pn / rn, po / ro, seed)      # crest factor falls
            self.assertGreater(rn, ro * 1.2, seed)       # and it is louder

    def test_never_clips_whatever_the_settings(self):
        for body in ({"comp": 0, "drive": 0, "rows": {k: {"vol": 1.5} for k in KINDS}}, {"comp": 1, "drive": 1, "snap": 1},
                     {"comp": 0, "drive": 1, "tight": 0, "rows": {k: {"vol": 1.5, "dens": 1} for k in KINDS}}):
            g = loop(5, **body)
            l, r = audio(g)
            self.assertLessEqual(max(max(map(abs, l)), max(map(abs, r))), .985, body)

    def test_drive_adds_harmonics(self):
        a, b = loop(7, comp=.5, drive=0, **solo("kick")), loop(7, comp=.5, drive=1, **solo("kick"))
        self.assertGreater(hf_ratio(audio(b)[0]), hf_ratio(audio(a)[0]) * 1.2)

    def test_snap_brightens_and_sharpens_the_attack(self):
        for kind in ("snare", "kick"):
            soft, sharp = loop(8, snap=0, comp=0, drive=0, **solo(kind)), loop(8, snap=1, comp=0, drive=0, **solo(kind))
            self.assertGreater(hf_ratio(audio(sharp)[0]), hf_ratio(audio(soft)[0]) * 1.1, kind)

    def test_tightness_shortens_decay(self):
        loose, tight = loop(9, tight=0, comp=0, drive=0, **solo("snare")), loop(9, tight=1, comp=0, drive=0, **solo("snare"))
        self.assertLess(energy(audio(tight)[0]), energy(audio(loose)[0]) * .85)
        loose, tight = loop(9, tight=0, comp=0, drive=0, **solo("hat")), loop(9, tight=1, comp=0, drive=0, **solo("hat"))
        self.assertLess(energy(audio(tight)[0]), energy(audio(loose)[0]) * .85)

    def test_pitch_and_hat_length_controls_reach_the_audio(self):
        a, b = loop(10, kick=40, var=0, **solo("kick")), loop(10, kick=70, var=0, **solo("kick"))
        za = lambda x: sum(1 for p, q in zip(x, x[1:]) if p * q < 0)
        self.assertGreater(za(audio(b)[0]), za(audio(a)[0]) * 1.2)
        s, l = loop(10, hatlen=.5, var=0, comp=0, **solo("hat")), loop(10, hatlen=2.5, var=0, comp=0, **solo("hat"))
        self.assertGreater(energy(audio(l)[0]), energy(audio(s)[0]) * 1.2)


class InstrumentSound(unittest.TestCase):
    """Per-instrument decay / tune / snap reach the audio, and only for that instrument."""

    def go(self, kind, **f):
        return loop(30, comp=0, drive=0, tight=.5, snap=.5, **solo(kind, **f))

    def test_decay(self):
        for kind in ("kick", "snare", "hat"):
            short, long_ = self.go(kind, decay=0), self.go(kind, decay=1)
            self.assertGreater(energy(audio(long_)[0]), energy(audio(short)[0]) * 1.5, kind)

    def test_tune_moves_pitch(self):
        zc = lambda x: sum(1 for p, q in zip(x, x[1:]) if p * q < 0)
        lo, hi = self.go("kick", tune=-12), self.go("kick", tune=12)   # the snare is mostly noise: crossings can't measure it
        self.assertGreater(zc(audio(hi)[0]), zc(audio(lo)[0]) * 1.3)
        a, b = self.go("snare", tune=-12), self.go("snare", tune=12)
        self.assertNotEqual(a["kit"]["rows"]["snare"][1], b["kit"]["rows"]["snare"][1])

    def test_snap(self):
        for kind in ("kick", "snare", "rim"):
            soft, sharp = self.go(kind, snap=0), self.go(kind, snap=1)
            self.assertGreater(hf_ratio(audio(sharp)[0]), hf_ratio(audio(soft)[0]) * 1.05, kind)

    def test_other_instruments_unchanged(self):
        base = loop(31, comp=0, drive=0)
        tweaked = loop(31, comp=0, drive=0, rows={"hat": {"decay": 1, "tune": 7, "snap": 1}})
        self.assertNotEqual(base["url"], tweaked["url"])
        both = {k: {"dens": 0} for k in KINDS}
        a = loop(31, comp=0, drive=0, rows={**both, "kick": {"dens": 1, "vrange": 0}})
        b = loop(31, comp=0, drive=0, rows={**both, "kick": {"dens": 1, "vrange": 0}, "hat": {"dens": 0, "decay": 1, "tune": 7, "snap": 1}})
        ea, eb = energy(audio(a)[0]), energy(audio(b)[0])   # not byte-equal in general
        self.assertAlmostEqual(eb / ea, 1.0, delta=.01)
        c = loop(31, comp=0, drive=0, rows={**both, "kick": {"dens": 1, "vrange": 0, "decay": 1}})
        self.assertGreater(energy(audio(c)[0]), ea * 1.3)

    def test_out_of_range_is_clamped(self):
        code, g = srv.post({"seed": 32, "rows": {"kick": {"decay": 99, "tune": -99, "snap": -5}, "hat": {"decay": "x", "tune": None}}})
        self.assertEqual(code, 200, g)
        self.assertEqual(g["kit"]["rows"]["kick"][0], 4.0)
        self.assertAlmostEqual(g["kit"]["rows"]["kick"][1], .5, delta=.001)


class Panning(unittest.TestCase):
    """pan 0 = left, 1 = right, per hit."""

    def balance(self, g):
        l, r = audio(g)
        return energy(l), energy(r)

    def test_position_slider_moves_the_sound(self):
        res = {}
        for pos in (0, .25, .5, .75, 1):
            el, er = self.balance(loop(20, comp=0, drive=0, **solo("hat", pan=pos)))
            res[pos] = er / max(el, 1e-12)
        self.assertLess(res[0], .01)
        self.assertGreater(res[1], 100)
        self.assertAlmostEqual(res[.5], 1, delta=.03)
        self.assertTrue(res[0] < res[.25] < res[.5] < res[.75] < res[1])

    def test_dice_range_scatters_and_matches_events(self):
        for seed in range(21, 25):
            g = loop(seed, comp=0, drive=0, **solo("hat", prange=1, pseed=5))
            hats = g["events"]
            el, er = self.balance(g)
            wl = sum(e[2] ** 2 * (1 - e[3]) ** 2 for e in hats)
            wr = sum(e[2] ** 2 * e[3] ** 2 for e in hats)
            self.assertAlmostEqual((el / er) / (wl / wr), 1, delta=.3, msg=seed)

    def test_dice_changes_pan_not_pattern(self):
        a, b = loop(40, **solo("hat", prange=1, pseed=1)), loop(40, **solo("hat", prange=1, pseed=2))
        self.assertEqual(a["grid"], b["grid"])
        self.assertNotEqual([e[3] for e in a["events"]], [e[3] for e in b["events"]])
        self.assertEqual([e[:3] for e in a["events"]], [e[:3] for e in b["events"]])

    def test_level_dice_range_lowers_some_hits(self):
        flat, rnd = loop(41, **solo("hat", vrange=0)), loop(41, **solo("hat", vrange=1, vseed=3))
        self.assertTrue(all(y <= x + 1e-9 for x, y in zip([e[2] for e in flat["events"]], [e[2] for e in rnd["events"]])))
        self.assertLess(energy(audio(rnd)[0]), energy(audio(flat)[0]))


class Edits(unittest.TestCase):
    def test_edits_change_the_audio_where_you_put_them(self):
        base = loop(50, loose=0, swing=0, **solo("hat"))
        taken = {i for i, v in enumerate(base["grid"]["hat"]) if v}
        free = next(i for i in range(32) if i not in taken)
        src = sorted(taken)[0]
        moved = loop(50, loose=0, swing=0, edits={"hat": [["mv", src, free]]}, **solo("hat"))
        self.assertEqual({i for i, v in enumerate(moved["grid"]["hat"]) if v}, (taken - {src}) | {free})
        step, rate = 60 / 84 / 4, 44100
        win = lambda g, i: energy(audio(g)[0], max(0, int(i * step * rate) - 20), int(i * step * rate) + 400)
        self.assertGreater(win(moved, free), 20 * (win(base, free) + 1e-9))
        self.assertLess(win(moved, src), .05 * win(base, src))

    def test_edit_validation(self):
        for edits in ("x", [1], {"hat": "x"}, {"hat": [["mv", "a", 1]]}, {"hat": [[1, 2]]}, {"hat": [["add", 999999]]}, {"hat": [["add", 1.5]]},
                      {"hat": [["add", True]]}, {"nope": [["add", 1]]}, {"hat": [["add", 1]] * 5000}):
            code, g = srv.post({"seed": 51, "edits": edits})
            self.assertEqual(code, 200, edits)

    def test_edits_reach_other_meters(self):
        g = loop(52, num=7, den=8, bars=2, rows={k: {"dens": 0} for k in KINDS}, edits={"rim": [["add", 20]]})
        self.assertEqual([i for i, v in enumerate(g["grid"]["rim"]) if v], [20])
        self.assertEqual(g["steps"], 28)


class Validation(unittest.TestCase):
    def test_bad_requests_400(self):
        for raw in (b"{not json", b"[]", b"3", b'"x"', b"null", b'{"x":"' + b"a" * 300000 + b'"}'):
            self.assertEqual(srv.post(None, raw=raw)[0], 400, raw[:20])
        for seed in ("abc", [1], {"a": 1}, "../../x"):
            self.assertEqual(srv.post({"seed": seed})[0], 400, seed)

    def test_empty_body_defaults(self):
        code, g = srv.post(None, raw=b"")
        self.assertEqual((code, g["bpm"], g["num"], g["den"], g["steps"]), (200, 84, 4, 4, 32))

    def test_out_of_range_values_clamped(self):
        code, g = srv.post({"seed": 60, "bpm": 1e5, "loose": 99, "swing": -5, "kick": 1e9, "snare": -1e9, "hatlen": 1e9, "var": 99,
                            "comp": 9, "drive": -9, "snap": 9, "tight": -9, "num": 999, "den": 3, "bars": 99,
                            "rows": {"hat": {"dens": 50, "vol": 50, "pan": 9, "vrange": 9, "prange": 9, "vseed": -4, "pseed": 1e12},
                                     "kick": {"dens": -3}}})
        self.assertEqual(code, 200, g)
        self.assertEqual((g["bpm"], g["num"], g["den"]), (160, 16, 4))
        self.assertTrue(g["steps"] <= 128 and all(0 <= e[3] <= 1 and e[2] < 1.7 for e in g["events"]))
        self.assertEqual(sum(g["grid"]["kick"]), 0)

    def test_every_meter_value_renders(self):
        for num in (1, 2, 16):
            for den in (2, 4, 8, 16):
                for bars in (1, 4):
                    code, g = srv.post({"seed": 61, "num": num, "den": den, "bars": bars})
                    self.assertEqual(code, 200, (num, den, bars, g))
                    self.assertTrue(4 <= g["steps"] <= 128)

    def test_garbage_types_fall_back(self):
        for body in ({"bpm": "fast"}, {"bpm": None}, {"loose": [1]}, {"rows": "x"}, {"rows": []}, {"rows": {"hat": "x"}}, {"rows": {"hat": []}},
                     {"rows": {"hat": {"dens": "a", "pan": None}}}, {"rows": {"nope": {"dens": 1}}}, {"num": "x"}, {"den": "4"}, {"den": [4]},
                     {"den": True}, {"bars": {}}, {"comp": "high"}):
            code, g = srv.post({"seed": 62, **body})
            self.assertEqual(code, 200, body)
            self.assertTrue(g["events"], body)

    def test_nan_infinity_unknown_keys(self):
        code, g = srv.post(None, raw=b'{"seed": 63, "bpm": NaN, "loose": Infinity, "rows": {"hat": {"dens": NaN, "vol": -Infinity}}}')
        self.assertIn(code, (200, 400))
        self.assertEqual(srv.post({"seed": 64, "evil": "../../etc/passwd", "url": "/x"})[0], 200)


class Robustness(unittest.TestCase):
    def test_concurrent_requests(self):
        with cf.ThreadPoolExecutor(8) as ex:
            res = list(ex.map(lambda s: srv.post({"seed": s, "bpm": 80 + s % 5, "num": 4 + s % 4}), range(100, 116)))
        self.assertTrue(all(c == 200 for c, _ in res))
        self.assertEqual(len({g["url"] for _, g in res}), 16)
        for _, g in res:
            self.assertGreater(len(audio(g)[0]), 44100)

    def test_client_hanging_up(self):
        host, port = srv.url.split("//")[1].split(":")
        s = socket.create_connection((host, int(port)))
        s.sendall(b"POST /api/loop HTTP/1.1\r\nContent-Length: 20\r\n\r\n{")
        s.close()
        self.assertEqual(srv.post({"seed": 120})[0], 200)


class Lifecycle(unittest.TestCase):
    def test_port_fallback(self):
        other = Server(PORT)
        try:
            self.assertNotEqual(other.url, srv.url)
            self.assertEqual(other.post({"seed": 1})[0], 200)
        finally:
            other.stop()


if __name__ == "__main__":
    unittest.main()
