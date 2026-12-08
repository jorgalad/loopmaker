"""Loose, clean drum loops in any time signature. Rhythms are regular polygons on a circle of
the bar's sixteenths (the polygon-drum-machine idea), then pushed off the grid: swing, lag, jitter."""
import random

AMP = {"kick": 0.9, "snare": 0.62, "ghost": 0.3, "clap": 0.4, "rim": 0.35, "hat": 0.28, "ohat": 0.3}  # event level at velocity 1
KINDS = ("kick", "snare", "ghost", "clap", "rim", "hat", "ohat")
MAX_STEPS = 128
ROLL_DIVS = (3, 6, 8)  # hits per beat in a roll: triplets, sextuplets, 32nds (at a quarter-note beat)
ADD_VEL = 0.85  # velocity of a hit the user adds by hand

# Per row: dens (share of notes that play), vol (level), pan (0 left .. 1 right),
# vrange/prange (how far the per-step dice spread level/pan), vseed/pseed (the dice; any number is one roll).
ROW = {"dens": 1.0, "vol": 1.0, "pan": 0.5, "vrange": 0.0, "vseed": 1, "prange": 0.0, "pseed": 1, "sseed": 1,  # sseed: which sample of the folder this row plays
       "decay": 0.5, "tune": 0.0, "snap": 0.5,
       "roll": 0.0}  # roll: share of beats replaced by a burst of 3, 6 or 8 even hits  # per-instrument sound: decay 0..1 (0.5 = as set globally), tune in semitones, snap 0..1
DEFAULTS = {
    "num": 4, "den": 4, "bars": 2, "bpm": 84, "loose": 0.55, "swing": 0.15,
    "kick": 52, "snare": 185, "hatlen": 1.0, "var": 0.3, "variety": 0.7,            # kit tuning
    "comp": 0.6, "drive": 0.25, "snap": 0.6, "tight": 0.5,          # sound: master compressor, saturation, transient, decay
    "rows": {
        "kick": {**ROW}, "snare": {**ROW, "vrange": 0.1}, "ghost": {**ROW, "dens": 0.6, "vrange": 0.3, "prange": 0.4},
        "clap": {**ROW}, "rim": {**ROW, "dens": 0.7, "vrange": 0.3, "prange": 0.5},
        "hat": {**ROW, "dens": 0.8, "vrange": 0.4, "prange": 0.6, "roll": 0.25}, "ohat": {**ROW, "vrange": 0.2, "prange": 0.4}},
    "edits": {},  # kind -> [["mv", from, to] | ["add", step] | ["del", step]], applied in order to one loop
}


def polygon(n, points=16, start=0):
    return sorted({(start + round(i * points / n)) % points for i in range(n)})


def steps_per_whole(den):
    return 12 if den in (6, 12) else 16


def layout(num, den, bars):
    """Steps are sixteenths (triplet eighths when den is 6 or 12). bar16 = steps in one bar; unit = steps in one beat."""
    ppw = steps_per_whole(den)
    bar16, unit = num * ppw // den, ppw // den
    while bar16 * bars > MAX_STEPS and bars > 1:
        bars -= 1
    while bar16 * bars < 8 and bars < 4:
        bars += 1
    return {"bar16": bar16, "unit": unit, "bars": bars, "steps": bar16 * bars}


def beat_groups(num, den, r):
    """Beats of the bar as group lengths in units: 6/8 -> 3+3, 5/4 -> 3+2 or 2+3, 4/4 -> 1+1+1+1."""
    if den == 8 and num % 3 == 0 and num >= 6:
        return [3] * (num // 3)
    if num <= 4:
        return [1] * num
    groups, rem = [], num
    while rem > 0:
        c = r.choice([2, 3])
        groups.append(c if rem >= c else rem)
        rem -= c
    if groups[-1] == 1:  # never leave a lone unit at the end
        groups.pop()
        groups[-1] += 1
    return groups


def apply_ops(lit, ops, steps):
    """lit: step -> velocity. Hand edits, in order; anything out of range or impossible is skipped."""
    ok = lambda s: isinstance(s, int) and not isinstance(s, bool) and 0 <= s < steps
    for op in ops:
        if not isinstance(op, (list, tuple)) or not op:
            continue
        kind, args = op[0], op[1:]
        if kind == "mv" and len(args) == 2 and ok(args[0]) and ok(args[1]):
            a, b = args
            if a in lit and (b not in lit or a == b):
                lit[b] = lit.pop(a)
        elif kind == "add" and len(args) == 1 and ok(args[0]) and args[0] not in lit:
            lit[args[0]] = ADD_VEL
        elif kind == "del" and len(args) == 1 and ok(args[0]):
            lit.pop(args[0], None)


def generate(seed, p):
    """p: DEFAULTS-shaped settings. Every random draw is made per (row, step) before any setting is
    applied, so moving a slider changes only what it controls, not the whole loop."""
    r = random.Random(seed)
    num, den = p["num"], p["den"]
    lay = layout(num, den, p["bars"])
    bar16, unit, steps = lay["bar16"], lay["unit"], lay["steps"]
    nbars = steps // bar16
    step = 60 / p["bpm"] * 4 / steps_per_whole(p["den"])
    base = {k: [0.0] * steps for k in KINDS}

    kick = polygon(min(r.choice([3, 3, 5, 5, 7]), bar16), bar16, r.choice([0, 0, 0, 1, 2]) % bar16)
    kick2 = set(kick)
    pick = r.choice(kick)
    kick2.discard(pick)
    kick2.add((pick + r.choice([-2, -1, 1, 2, 3])) % bar16)
    for bar in range(nbars):
        for i, s in enumerate(kick if bar % 2 == 0 else sorted(kick2)):
            base["kick"][bar * bar16 + s] = 1.0 if i == 0 else r.uniform(0.6, 0.85)

    groups = beat_groups(num, den, r)
    starts = [sum(groups[:i]) * unit for i in range(len(groups))]
    if len(groups) >= 2 and r.random() < 0.3:
        snare = [starts[len(groups) // 2]]                      # half-time: one snare mid-bar
    else:
        snare = [s for i, s in enumerate(starts) if i % 2 == 1]  # backbeat: every second group
    if not snare:
        snare = [bar16 // 2]
    if r.random() < 0.2 and len(snare) > 1:
        snare[-1] = min(bar16 - 1, snare[-1] + 1)                # a late last snare
    ghosts = [s for s in range(1, bar16, 2) if s not in snare]
    for bar in range(nbars):
        for s in snare:
            base["snare"][bar * bar16 + s] = r.uniform(0.85, 1.0)
        for _ in range(r.randrange(4)):
            if ghosts:
                base["ghost"][bar * bar16 + r.choice(ghosts)] = r.uniform(0.4, 0.7)
    if r.random() < 0.6:
        for bar in range(nbars):
            for s in snare:
                base["clap"][bar * bar16 + s] = r.uniform(0.5, 0.8)
    for _ in range(r.choice([1, 2, 3, 4])):
        base["rim"][r.randrange(steps)] = r.uniform(0.5, 0.9)

    hat = polygon(min(r.choice([5, 6, 7, 9, 11]), bar16), bar16, r.randrange(min(4, bar16)))
    for bar in range(nbars):
        for i, s in enumerate(hat):
            base["hat"][bar * bar16 + s] = (0.9 if i % 2 == 0 else 0.55) * r.uniform(0.8, 1.0)
    base["ohat"][r.choice(hat) + bar16 * r.randrange(nbars)] = 0.8

    lag = {"kick": 0.0, "snare": 0.012, "ghost": 0.01, "clap": 0.015, "rim": 0.0, "hat": -0.004, "ohat": 0.0}
    # per-row dice have their own streams: re-rolling one row's pan or level leaves everything else alone
    row = {k: {**ROW, **p["rows"][k]} for k in KINDS}
    stream = lambda k, what, n: random.Random("%s-%s-%s-%s" % (seed, k, what, n))
    pr = {k: stream(k, "pan", row[k]["pseed"]) for k in KINDS}
    vr = {k: stream(k, "lvl", row[k]["vseed"]) for k in KINDS}
    draws = {k: [(r.random(), pr[k].random(), vr[k].random(), r.gauss(0, 1)) for _ in range(steps)] for k in KINDS}
    kv = [r.uniform(-1, 1) for _ in range(3)]

    events, grid, rolls = [], {k: [0] * steps for k in KINDS}, {}
    for kind in KINDS:
        c = row[kind]
        lit = {i: v for i, v in enumerate(base[kind]) if v and draws[kind][i][0] < c["dens"]}
        apply_ops(lit, p["edits"].get(kind, []), steps)
        bursts = []  # rolls: a beat's hits are replaced by n evenly spaced ones
        for b in range(steps // unit):
            rs = stream(kind, "roll", b)  # own stream per beat, fully drawn first so the slider never reshuffles
            u, n = rs.random(), rs.choice(ROLL_DIVS)
            subs = [(rs.random(), rs.uniform(0.45, 0.8), rs.gauss(0, 1)) for _ in range(max(ROLL_DIVS))]
            if u < c["roll"]:
                bursts.append((b, n, subs))
                for i in range(b * unit, (b + 1) * unit):
                    lit.pop(i, None)
                rolls.setdefault(kind, []).append([b * unit, n])
        for i, v in sorted(lit.items()):
            _, up, uv, ug = draws[kind][i]
            grid[kind][i] = 1
            t = i * step + (p["swing"] * step if i % 2 else 0)
            t += p["loose"] * (lag[kind] + ug * (0.009 if kind in ("kick", "snare") else 0.014))
            level = c["vol"] * (1 - c["vrange"] * uv)                     # the dice only ever lowers a hit
            pan = min(1.0, max(0.0, c["pan"] + (2 * up - 1) * 0.5 * c["prange"]))
            events.append([round(max(0.0, t), 4), ":" + kind, round(AMP[kind] * v * level, 3), round(pan, 3)])
        for b, n, subs in bursts:
            _, up, uv, _ = draws[kind][b * unit]
            level = c["vol"] * (1 - c["vrange"] * uv)
            pan = min(1.0, max(0.0, c["pan"] + (2 * up - 1) * 0.5 * c["prange"]))
            for j in range(n):
                d, v, ug = subs[j]
                if d < c["dens"]:
                    t = (b * unit + j * unit / n) * step + p["loose"] * (lag[kind] + ug * 0.014)
                    events.append([round(max(0.0, t), 4), ":" + kind, round(AMP[kind] * (0.9 if j == 0 else v) * level, 3), round(pan, 3)])
    events.sort()
    k = p["var"]
    kit = {"kick": round(p["kick"] * (1 + 0.15 * k * kv[0]), 1), "snare": round(p["snare"] * (1 + 0.15 * k * kv[1]), 1),
           "hat": round(p["hatlen"] * (1 + 0.4 * k * kv[2]), 2),
           "tight": p["tight"], "snap": p["snap"], "comp": p["comp"], "drive": p["drive"],
           # per instrument: decay multiplier 0.25..4, pitch multiplier, effective snap (0.5 keeps the global snap)
           "rows": {k: (round(4 ** (2 * row[k]["decay"] - 1), 3), round(2 ** (row[k]["tune"] / 12), 4),
                        round(min(1.0, p["snap"] * 2 * row[k]["snap"]), 3)) for k in KINDS}}
    return {"seed": seed, "bpm": p["bpm"], "num": num, "den": den, **lay, "length": steps * step,
            "events": events, "kit": kit, "grid": grid, "rolls": rolls}


def render_events(g):
    """The events to render. A sampled instrument is monophonic like a drum pad: each hit gets a duration, the time to the next
    hit of its group (hat and open hat share one), so long samples never pile up; synth voices have their own short envelopes."""
    sampled, starts = g["kit"].get("samples", {}), {}
    group = lambda k: "hat" if k in ("hat", "ohat") else k
    for t, k, _, _ in g["events"]:
        starts.setdefault(group(k[1:]), []).append(t)

    def hit(t, k, a, p):
        if k[1:] not in sampled:
            return (t, k, a, p)
        nxt = min((s for s in starts[group(k[1:])] if s > t + 1e-6), default=g.get("length", t + 3))
        return (t, k, a, p, round(nxt - t, 4))
    return [hit(*e) for e in g["events"]]


BATCH_DEFAULTS = {"meters": [[4, 4], [3, 4]], "bars": [2, 4], "bpm": [76, 100], "dens": [0.5, 1.0], "loose": [0.3, 0.7],
                  "swing": [0.05, 0.3], "roll": [0.0, 0.4], "variety": [0.5, 1.0]}


def random_sound(rng):
    """One kit's worth of sound settings (pitches, compressor, per-instrument decay/tune/snap), all within usable ranges."""
    u = rng.uniform
    return {"kick": u(44, 62), "snare": u(165, 230), "hatlen": u(.7, 1.4), "var": u(.1, .5), "comp": u(.45, .8), "drive": u(.1, .45),
            "snap": u(.4, .8), "tight": u(.3, .7),
            "rows": {k: {"decay": u(.35, .65), "tune": rng.randint(-3, 3), "snap": u(.4, .75)} for k in KINDS}}


def random_settings(rng, c, sound=None):
    """One random but usable set of request settings (before the server clamps them) inside constraints c:
    meters, bars (choices); bpm, dens (non-kick/snare rows), loose, swing, roll (hat), variety (sample variety) as [lo, hi].
    `sound` (from random_sound) keeps the kit identical across loops; without it each loop gets its own."""
    u = rng.uniform
    rg = lambda k: (c[k][0], max(c[k][0], c[k][1]))
    sound = sound or random_sound(rng)
    num, den = rng.choice(c["meters"])
    body = {"num": num, "den": den, "bars": rng.choice(c["bars"]), "bpm": round(u(*rg("bpm"))), "loose": u(*rg("loose")),
            "swing": u(*rg("swing")), "variety": u(*rg("variety")), **{k: v for k, v in sound.items() if k != "rows"}, "rows": {}}
    for k in KINDS:
        lo, hi = rg("dens")
        body["rows"][k] = {"dens": u(max(lo, .9), 1) if k in ("kick", "snare") else u(lo, hi), "vrange": u(0, .35), "prange": u(0, .5),
                           "vseed": rng.randrange(1, 999), "pseed": rng.randrange(1, 999), "sseed": rng.randrange(1, 10**6), **sound["rows"][k],
                           "roll": u(*rg("roll")) if k == "hat" and rng.random() < .6 else 0}
    return body


if __name__ == "__main__":
    import copy
    for sd in range(100):
        g = generate(sd, copy.deepcopy(DEFAULTS))
        assert g == generate(sd, copy.deepcopy(DEFAULTS)) and g["events"]
    print("ok")
