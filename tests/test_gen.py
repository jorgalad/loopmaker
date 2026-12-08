"""Pattern generator: pure logic."""
import copy, itertools, math, os, sys, unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import gen
from gen import DEFAULTS, KINDS, generate, layout, polygon

SEEDS = range(80)
METERS = [(n, d) for d in (2, 4, 8, 16) for n in range(1, 17)]


def P(g=None, rows=None, edits=None):
    """Defaults; g overrides globals, rows = {kind: {field: value}} overrides row fields."""
    p = copy.deepcopy(DEFAULTS)
    p["rows"]["hat"]["roll"] = 0  # tests of the plain grid; Rolls below turn it on
    p.update(g or {})
    for k, f in (rows or {}).items():
        p["rows"][k].update(f)
    p["edits"] = edits or {}
    return p


def only(kind, g=None, **f):
    rows = {k: {"dens": 0} for k in KINDS}
    rows[kind] = {"dens": 1, **f}
    return P(g, rows)


def ev(g, kind, i=None):
    return [e for e in g["events"] if e[1] == ":" + kind]


class Meter(unittest.TestCase):
    def test_layout_arithmetic(self):
        self.assertEqual(layout(4, 4, 2), {"bar16": 16, "unit": 4, "bars": 2, "steps": 32})
        self.assertEqual(layout(5, 4, 2)["steps"], 40)
        self.assertEqual(layout(6, 8, 2), {"bar16": 12, "unit": 2, "bars": 2, "steps": 24})
        self.assertEqual(layout(7, 8, 1)["steps"], 14)
        self.assertEqual(layout(3, 2, 1)["steps"], 24)

    def test_layout_bounds_for_every_meter(self):
        for (n, d), bars in itertools.product(METERS, (1, 2, 4)):
            lay = layout(n, d, bars)
            self.assertLessEqual(lay["steps"], 128, (n, d, bars))
            self.assertGreaterEqual(lay["steps"], min(8, lay["bar16"] * 4))
            self.assertEqual(lay["steps"], lay["bar16"] * lay["bars"])

    def test_every_meter_generates_a_sane_loop(self):
        for (n, d), bars in itertools.product(METERS, (1, 2, 4)):
            g = generate(3, P({"num": n, "den": d, "bars": bars}))
            self.assertEqual(g["steps"], len(g["grid"]["kick"]), (n, d))
            self.assertTrue(g["events"], (n, d))
            step = 60 / g["bpm"] / 4
            self.assertAlmostEqual(g["length"], g["steps"] * step)
            for t, k, a, pan in g["events"]:
                self.assertTrue(0 <= t < g["length"] + 0.1 and 0 <= pan <= 1 and a > 0, (n, d, t))

    def test_bar_length_matches_time_signature(self):
        for n, d in ((4, 4), (5, 4), (6, 8), (7, 8), (9, 8), (12, 8), (3, 4), (7, 4)):
            g = generate(1, P({"num": n, "den": d, "bars": 1}))
            self.assertAlmostEqual(g["length"], n * (4 / d) * 60 / 84, msg=(n, d))  # beats of the denominator, bpm = quarter

    def test_snare_follows_the_groups(self):
        """6/8 is 3+3: the backbeat sits on the second dotted-quarter (sixteenth 6 of 12)."""
        for s in range(40):
            g = generate(s, P({"num": 6, "den": 8, "bars": 1, "loose": 0, "swing": 0}, {"snare": {}}))
            hits = [i for i, v in enumerate(g["grid"]["snare"]) if v]
            self.assertTrue(set(hits) <= {6, 7}, (s, hits))
        for s in range(40):  # 4/4: beats 2 and 4, or half-time on 3
            hits = {i for i, v in enumerate(generate(s, P())["grid"]["snare"][:16]) if v}
            self.assertTrue(hits in ({4, 12}, {4, 13}, {8}), (s, hits))

    def test_odd_meters_get_uneven_groups(self):
        import random
        for n in (5, 7, 11, 13):
            for s in range(30):
                gr = gen.beat_groups(n, 4, random.Random(s))
                self.assertEqual(sum(gr), n)
                self.assertTrue(all(2 <= x <= 4 for x in gr), gr)
        self.assertEqual(gen.beat_groups(9, 8, random.Random(0)), [3, 3, 3])
        self.assertEqual(gen.beat_groups(4, 4, random.Random(0)), [1, 1, 1, 1])

    def test_denominator_changes_step_count_not_tempo_grid(self):
        a, b = generate(1, P({"num": 4, "den": 4})), generate(1, P({"num": 4, "den": 8}))
        self.assertEqual(a["steps"], 32)
        self.assertEqual(b["steps"], 16)
        self.assertAlmostEqual(a["length"], 2 * b["length"])


class Basics(unittest.TestCase):
    def test_deterministic_and_pure(self):
        p = P()
        before = copy.deepcopy(p)
        for s in SEEDS:
            self.assertEqual(generate(s, p), generate(s, copy.deepcopy(p)))
        self.assertEqual(p, before)

    def test_events_well_formed(self):
        for s in SEEDS:
            g = generate(s, P({"bpm": 60 + s % 70, "loose": (s % 11) / 10, "swing": (s % 7) / 10}))
            self.assertEqual(g["events"], sorted(g["events"]))
            self.assertEqual(sum(map(sum, g["grid"].values())), len(g["events"]))
            self.assertTrue(sum(g["grid"]["kick"]) and sum(g["grid"]["snare"]), s)
            for t, kind, amp, pan in g["events"]:
                self.assertTrue(kind[1:] in KINDS and 0 <= t < g["length"] + 0.1 and 0 < amp < 1.7 and 0 <= pan <= 1)

    def test_kit_and_sound_passthrough(self):
        for s in SEEDS[:20]:
            g = generate(s, P({"var": 0, "kick": 60, "snare": 200, "hatlen": 1.5, "comp": .9, "drive": .1, "snap": .7, "tight": .2}))
            kit = {k: v for k, v in g["kit"].items() if k != "rows"}
            self.assertEqual(kit, {"kick": 60, "snare": 200, "hat": 1.5, "tight": .2, "snap": .7, "comp": .9, "drive": .1})
            kit = generate(s, P({"var": 1}))["kit"]
            self.assertTrue(44 <= kit["kick"] <= 60 and 157 <= kit["snare"] <= 213 and 0.6 <= kit["hat"] <= 1.4)

    def test_polygon(self):
        self.assertEqual(polygon(4, 16), [0, 4, 8, 12])
        for n in range(1, 17):
            for st in range(16):
                pts = polygon(n, 16, st)
                self.assertTrue(all(0 <= x < 16 for x in pts) and len(pts) == len(set(pts)))


class Density(unittest.TestCase):
    def test_zero_silences_only_that_row(self):
        ref = generate(5, P())
        for kind in KINDS:
            g = generate(5, P(rows={kind: {"dens": 0}}))
            self.assertEqual(sum(g["grid"][kind]), 0)
            for o in KINDS:
                if o != kind:
                    self.assertEqual(g["grid"][o], ref["grid"][o])

    def test_monotonic_subset_and_stable_survivors(self):
        for s in SEEDS:
            prev = None
            for d in (0, .2, .4, .6, .8, 1):
                g = generate(s, P(rows={k: {"dens": d} for k in ("hat", "ghost", "rim")}))
                cur = {tuple(e) for e in g["events"]}
                if prev is not None:
                    self.assertTrue(prev <= cur, (s, d))
                prev = cur

    def test_average_matches_slider(self):
        full = sum(sum(generate(s, only("hat"))["grid"]["hat"]) for s in range(300))
        half = sum(sum(generate(s, only("hat", dens=.5))["grid"]["hat"]) for s in range(300))
        self.assertAlmostEqual(half / full, .5, delta=.06)


class Level(unittest.TestCase):
    def amps(self, g, k):
        return [e[2] for e in ev(g, k)]

    def test_volume_scales_only_its_row(self):
        for s in SEEDS[:20]:
            a, b = generate(s, P()), generate(s, P(rows={"hat": {"vol": 1.5}}))
            for x, y in zip(self.amps(a, "hat"), self.amps(b, "hat")):
                self.assertAlmostEqual(y, x * 1.5, delta=.002)
            for k in KINDS:
                if k != "hat":
                    self.assertEqual(self.amps(a, k), self.amps(b, k))
            self.assertEqual([e[0] for e in a["events"]], [e[0] for e in b["events"]])

    def test_range_zero_is_flat_and_range_one_spreads_downwards(self):
        for s in SEEDS[:20]:
            flat = generate(s, only("hat", vrange=0))
            rnd = generate(s, only("hat", vrange=1))
            for x, y in zip(self.amps(flat, "hat"), self.amps(rnd, "hat")):
                self.assertLessEqual(y, x + 1e-9)   # the dice only lowers a hit
        spread = [e[2] for s in SEEDS for e in ev(generate(s, only("hat", vrange=1)), "hat")]
        self.assertLess(min(spread), .05 * max(spread)); self.assertGreater(len(set(spread)), 40)

    def test_range_is_proportional(self):
        for s in SEEDS[:20]:
            f, h = (generate(s, only("hat", vrange=r)) for r in (0, .5))
            for x, y in zip(self.amps(f, "hat"), self.amps(h, "hat")):
                self.assertGreaterEqual(y, x * .5 - .002)

    def test_level_dice_reproducible_reroll_changes_only_level(self):
        for s in SEEDS[:20]:
            a, b, c = (generate(s, P(rows={"hat": {"vrange": .8, "vseed": n}})) for n in (3, 3, 4))
            self.assertEqual(a, b)
            self.assertNotEqual(self.amps(a, "hat"), self.amps(c, "hat"))
            self.assertEqual([e[:2] + e[3:] for e in a["events"]], [e[:2] + e[3:] for e in c["events"]])
            self.assertEqual(a["grid"], c["grid"])

    def test_level_dice_per_row_independent(self):
        a = generate(2, P(rows={"hat": {"vrange": .8, "vseed": 1}, "rim": {"vrange": .8}}))
        b = generate(2, P(rows={"hat": {"vrange": .8, "vseed": 2}, "rim": {"vrange": .8}}))
        self.assertEqual(self.amps(a, "rim"), self.amps(b, "rim"))


class Pan(unittest.TestCase):
    def pans(self, g, k):
        return [e[3] for e in ev(g, k)]

    def test_pan_position_with_no_range(self):
        for pos in (0, .25, .5, 1):
            g = generate(1, P(rows={k: {"pan": pos, "prange": 0} for k in KINDS}))
            self.assertTrue(all(e[3] == pos for e in g["events"]), pos)

    def test_range_spreads_around_position_and_clamps(self):
        pans = [p for s in SEEDS for p in self.pans(generate(s, only("hat", pan=.5, prange=1)), "hat")]
        self.assertTrue(min(pans) < .1 and max(pans) > .9 and abs(sum(pans) / len(pans) - .5) < .03)
        narrow = [p for s in SEEDS for p in self.pans(generate(s, only("hat", pan=.5, prange=.2)), "hat")]
        self.assertTrue(.4 - 1e-9 <= min(narrow) and max(narrow) <= .6 + 1e-9)
        edge = [p for s in SEEDS for p in self.pans(generate(s, only("hat", pan=1, prange=1)), "hat")]
        self.assertTrue(max(edge) == 1 and min(edge) >= .5 - 1e-9)

    def test_dice_reproducible_reroll_changes_only_pan(self):
        for s in SEEDS[:20]:
            a, b, c = (generate(s, P(rows={"hat": {"prange": .8, "pseed": n}})) for n in (5, 5, 6))
            self.assertEqual(a, b)
            self.assertNotEqual(self.pans(a, "hat"), self.pans(c, "hat"))
            self.assertEqual([e[:3] for e in a["events"]], [e[:3] for e in c["events"]])

    def test_pan_and_level_dice_are_independent_streams(self):
        a = generate(4, P(rows={"hat": {"prange": .8, "vrange": .8, "vseed": 1}}))
        b = generate(4, P(rows={"hat": {"prange": .8, "vrange": .8, "vseed": 9}}))
        self.assertEqual(self.pans(a, "hat"), self.pans(b, "hat"))

    def test_density_does_not_reshuffle_dice(self):
        for s in SEEDS[:20]:
            full = {(e[0], e[1]): e[2:] for e in generate(s, P(rows={"hat": {"dens": 1, "prange": .9, "vrange": .9}}))["events"]}
            thin = {(e[0], e[1]): e[2:] for e in generate(s, P(rows={"hat": {"dens": .4, "prange": .9, "vrange": .9}}))["events"]}
            for key, v in thin.items():
                self.assertEqual(full[key], v)


class Timing(unittest.TestCase):
    def test_on_grid_without_looseness_and_swing(self):
        for s in SEEDS[:20]:
            g = generate(s, P({"loose": 0, "swing": 0}))
            step = 60 / g["bpm"] / 4
            for t, *_ in g["events"]:
                self.assertAlmostEqual(t / step, round(t / step), delta=.002)

    def test_swing_delays_odd_steps(self):
        step = 60 / 84 / 4
        g = generate(2, only("hat", {"loose": 0, "swing": .4}))
        steps = [i for i, v in enumerate(g["grid"]["hat"]) if v]
        for e, i in zip(sorted(ev(g, "hat")), steps):
            self.assertAlmostEqual(e[0] / step, i + (.4 if i % 2 else 0), delta=.002)

    def test_loose_not_sloppy(self):
        a, b = generate(3, P({"loose": 0, "swing": 0})), generate(3, P({"loose": 1, "swing": 0}))
        self.assertNotEqual([e[0] for e in a["events"]], [e[0] for e in b["events"]])
        self.assertLess(max(abs(x[0] - y[0]) for x, y in zip(a["events"], b["events"])), .2)


class Edits(unittest.TestCase):
    def hits(self, g, k):
        return {i for i, v in enumerate(g["grid"][k]) if v}

    def test_move_add_delete(self):
        base = generate(1, P())
        h = sorted(self.hits(base, "snare"))
        free = next(i for i in range(32) if i not in self.hits(base, "snare"))
        moved = generate(1, P(edits={"snare": [["mv", h[0], free]]}))
        self.assertEqual(self.hits(moved, "snare"), (self.hits(base, "snare") - {h[0]}) | {free})
        added = generate(1, P(edits={"snare": [["add", free]]}))
        self.assertEqual(self.hits(added, "snare"), self.hits(base, "snare") | {free})
        deleted = generate(1, P(edits={"snare": [["del", h[0]]]}))
        self.assertEqual(self.hits(deleted, "snare"), self.hits(base, "snare") - {h[0]})
        for g in (moved, added, deleted):
            self.assertEqual(sum(map(sum, g["grid"].values())), len(g["events"]))

    def test_move_keeps_velocity_and_other_rows(self):
        flat = {"snare": {"vrange": 0}}
        base = generate(1, P(rows=flat))
        h = sorted(self.hits(base, "snare"))[0]
        free = next(i for i in range(32) if i not in self.hits(base, "snare"))
        moved = generate(1, P(rows=flat, edits={"snare": [["mv", h, free]]}))
        self.assertEqual(sorted(e[2] for e in ev(base, "snare")), sorted(e[2] for e in ev(moved, "snare")))
        for k in KINDS:
            if k != "snare":
                self.assertEqual(ev(base, k), ev(moved, k))

    def test_added_hit_has_the_default_velocity(self):
        g = generate(1, P(rows={"hat": {"dens": 0, "vrange": 0}}, edits={"hat": [["add", 3]]}))
        self.assertEqual(self.hits(g, "hat"), {3})
        self.assertAlmostEqual(ev(g, "hat")[0][2], .28 * gen.ADD_VEL, delta=.002)

    def test_bad_ops_are_ignored(self):
        base = generate(1, P())
        free = next(i for i in range(32) if i not in self.hits(base, "snare"))
        h = sorted(self.hits(base, "snare"))
        junk = [["mv", free, 3], ["mv", h[0], h[-1]], ["mv", -1, 2], ["mv", 2, 999], ["add", 999], ["add", -3], ["del", 999], ["add", 1.5],
                ["zap", 1], [], "x", None, ["mv", 1], ["add", True], ["mv", h[0], h[0]]]
        self.assertEqual(generate(1, P(edits={"snare": junk}))["grid"], base["grid"])

    def test_ops_apply_in_order(self):
        g = generate(1, P(rows={"hat": {"dens": 0}}, edits={"hat": [["add", 3], ["mv", 3, 5], ["mv", 5, 9], ["del", 9], ["add", 2]]}))
        self.assertEqual(self.hits(g, "hat"), {2})

    def test_edits_survive_other_slider_changes(self):
        edits = {"hat": [["add", 7]]}
        for bpm in (70, 100):
            self.assertIn(7, self.hits(generate(4, P({"bpm": bpm}, edits=edits)), "hat"))

    def test_edit_timing_uses_the_slot(self):
        g = generate(1, P({"loose": 0, "swing": 0}, rows={"hat": {"dens": 0}}, edits={"hat": [["add", 6]]}))
        self.assertAlmostEqual(ev(g, "hat")[0][0], 6 * 60 / 84 / 4, delta=1e-3)


class InstrumentSound(unittest.TestCase):
    def rows(self, **f):
        return generate(1, P(rows={"snare": f}))["kit"]["rows"]

    def test_defaults_are_neutral(self):
        for k, (dec, tune, snap) in generate(1, P())["kit"]["rows"].items():
            self.assertEqual((dec, tune), (1.0, 1.0), k)
            self.assertAlmostEqual(snap, DEFAULTS["snap"], delta=.001)

    def test_decay_maps_quarter_to_four_times(self):
        for d, want in ((0, .25), (.5, 1), (1, 4)):
            self.assertAlmostEqual(self.rows(decay=d)["snare"][0], want, delta=.001)

    def test_tune_is_semitones(self):
        for st, want in ((0, 1), (12, 2), (-12, .5), (7, 2 ** (7 / 12))):
            self.assertAlmostEqual(self.rows(tune=st)["snare"][1], want, delta=.001)

    def test_snap_scales_the_global_and_caps_at_one(self):
        self.assertAlmostEqual(self.rows(snap=0)["snare"][2], 0)
        self.assertAlmostEqual(self.rows(snap=1)["snare"][2], 1.0)
        self.assertAlmostEqual(generate(1, P({"snap": .3}, rows={"snare": {"snap": .5}}))["kit"]["rows"]["snare"][2], .3)

    def test_only_that_instrument_changes_and_the_pattern_never_does(self):
        a, b = generate(2, P()), generate(2, P(rows={"hat": {"decay": 1, "tune": 5, "snap": 1}}))
        self.assertEqual(a["events"], b["events"])
        self.assertEqual(a["grid"], b["grid"])
        for k in KINDS:
            if k != "hat":
                self.assertEqual(a["kit"]["rows"][k], b["kit"]["rows"][k])
        self.assertNotEqual(a["kit"]["rows"]["hat"], b["kit"]["rows"]["hat"])


class RenderEvents(unittest.TestCase):
    def test_events_are_plain_and_finite(self):
        ev = gen.render_events(generate(1, P()))
        self.assertTrue(ev and all(len(e) == 4 and e[1][1:] in KINDS and 0 <= e[3] <= 1 for e in ev))   # no samples: no durations


class Choke(unittest.TestCase):
    def test_sampled_hits_are_cut_at_the_next_hit_of_their_pad(self):
        g = generate(5, P()); g["kit"]["samples"] = {"kick": "/x/k.wav", "hat": "/x/h.wav", "ohat": "/x/o.wav"}
        got = [(e[0], e[1][1:], e[4] if len(e) > 4 else "") for e in gen.render_events(g)]
        self.assertTrue(all((d != "") == (k in ("kick", "hat", "ohat")) for _, k, d in got))      # only sampled rows get a duration
        times = {"kick": [t for t, k, _ in got if k == "kick"], "hat": sorted(t for t, k, _ in got if k in ("hat", "ohat"))}
        for t, k, d in got:
            if d == "": continue
            group = times["kick"] if k == "kick" else times["hat"]
            later = [s for s in group if s > t + 1e-6]
            self.assertAlmostEqual(float(d), (min(later) if later else g["length"]) - t, delta=1e-3, msg=(t, k))   # hat and open hat choke each other


if __name__ == "__main__":
    unittest.main()
