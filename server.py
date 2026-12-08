"""loopmaker: serves the UI, generates loops (gen.py) and renders them (render.py, numpy).
Run: python3 server.py  ->  http://localhost:8791"""
import hashlib, json, os, random, re, shutil, subprocess, sys, threading, urllib.parse
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import gen, mpc, render, samples

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.environ.get("LOOPMAKER_OUT", os.path.join(ROOT, "out"))
WORK = os.environ.get("LOOPMAKER_WORK", os.path.join(ROOT, ".work"))
BATCH_ROOT = os.environ.get("LOOPMAKER_BATCH_ROOT", os.path.join(ROOT, "batches"))  # default home of batch folders; the page can pick another
os.makedirs(OUT, exist_ok=True)
os.makedirs(BATCH_ROOT, exist_ok=True)
os.makedirs(WORK, exist_ok=True)
UPLOADS, PREP = os.path.join(WORK, "uploads"), os.path.join(WORK, "prepared")
LIB = samples.Library(os.path.join(WORK, "library.json"), exclude=(OUT, WORK))

render_lock = threading.Lock()  # one render at a time: a burst of requests must not starve the machine


def render_loop_wav(path, g):
    """Render loop g (events + kit, maybe with samples) to the WAV `path`."""
    with render_lock:
        render.render(path, gen.render_events(g), g["kit"])


def clamp(x, lo, hi, default):
    try:
        return min(hi, max(lo, float(x)))
    except (TypeError, ValueError):
        return default


def pick_folder(prompt="Folder with your drum samples (subfolders are included)"):
    """The macOS Finder folder dialog (the server runs on this Mac); None if the user cancels."""
    if sys.platform != "darwin":
        raise ValueError("no folder dialog on this system: type the folder path instead")
    p = subprocess.run(["osascript", "-e", 'tell application "System Events" to activate',
                        "-e", 'POSIX path of (choose folder with prompt "%s")' % prompt],
                       capture_output=True, text=True, timeout=600)
    return p.stdout.strip() or None if p.returncode == 0 else None


ROWKIND = {"ghost": "snare"}  # a ghost note is a quiet snare


def usable(path):
    """A sample the server may read: one the user uploaded or one found by the library scan. Nothing else on disk."""
    return isinstance(path, str) and (LIB.has(path) or os.path.dirname(path) == UPLOADS) and os.path.isfile(path)


def render_loop(seed, p):
    """Generate + render one loop (cached by seed and settings); returns (response dict, file name in OUT)."""
    g = gen.generate(seed, p)
    picks, auto = {}, LIB.by_kind() if p["auto"] else {}
    for k in gen.KINDS:  # which sample each instrument plays in THIS loop: decided by the seed, so it is repeatable
        r, pool = random.Random("%s-%s-pick" % (p["rows"][k]["sseed"], k)), p["pools"].get(k)
        if pool:  # loaded by hand: that sample, or (variety) one of the similar ones
            picks[k] = pool[0] if len(pool) == 1 or r.random() >= p["variety"] else r.choice(pool[1:])
        elif auto.get(ROWKIND.get(k, k)):  # nothing loaded: any sample of this kind from the scanned folder
            picks[k] = r.choice(auto[ROWKIND.get(k, k)])
    render_g = g
    if picks:
        prepared = {k: samples.prepare(v, p["rows"][k]["tune"], p["rows"][k]["decay"], PREP) for k, v in picks.items()}
        render_g = {**g, "kit": {**g["kit"], "samples": prepared}}
        g["samples"] = {k: os.path.basename(v) for k, v in picks.items()}
    name = "loop-%d-%s.wav" % (seed, hashlib.md5(json.dumps([p, picks, render.VERSION], sort_keys=True).encode()).hexdigest()[:8])
    if not os.path.exists(os.path.join(OUT, name)):
        tmp = os.path.join(OUT, name + ".part")  # a half-written file must never be mistaken for a cached loop
        render_loop_wav(tmp, render_g)
        os.replace(tmp, os.path.join(OUT, name))
    g["url"] = "/out/" + name
    return g, name


BATCH = {"root": BATCH_ROOT, "state": "idle", "done": 0, "total": 0, "dir": None, "files": [], "error": None, "programs": []}


def batch_constraints(c):
    """Trust boundary for the batch form: choices from fixed lists, ranges clamped and ordered."""
    c, d = c if isinstance(c, dict) else {}, gen.BATCH_DEFAULTS
    meters = [m for m in (c.get("meters") or []) if m in ([4, 4], [3, 4], [6, 8], [5, 4], [2, 4], [7, 8])] or d["meters"]
    bars = [b for b in (c.get("bars") or []) if b in (1, 2, 4)] or d["bars"]
    out = {"meters": meters, "bars": bars}
    lim = {"bpm": (50, 160), "dens": (0, 1), "loose": (0, 1), "swing": (0, 0.6), "roll": (0, 1), "variety": (0, 1)}
    for k, (lo, hi) in lim.items():
        v = c.get(k) if isinstance(c.get(k), list) and len(c.get(k)) == 2 else d[k]
        a, b = clamp(v[0], lo, hi, d[k][0]), clamp(v[1], lo, hi, d[k][1])
        out[k] = [min(a, b), max(a, b)]
    return out


ANIMALS = ("otter fox wolf lynx hare mole seal crab moth wren crow swan hawk kiwi toad newt bat bear boar deer elk ibis "
           "lark orca puma yak zebra panda koala gecko heron finch bison camel dingo eagle goose horse lemur llama mouse "
           "okapi raven robin shark snail squid stork tiger trout viper whale").split()


def loop_name(rng, folder, p):
    """'3-4_84bpm_otter7': time signature, tempo, then an animal and a digit to remember it by; never one that exists in folder."""
    while True:
        name = "%d-%d_%dbpm_%s%d" % (p["num"], p["den"], p["bpm"], rng.choice(ANIMALS), rng.randrange(10))
        if not os.path.exists(os.path.join(folder, name + ".wav")):
            return name


def run_batch(count, per_kit, folder, c, pools, auto, export):
    """Plain batch: `count` loops (wav) into `folder`. With export: `count` KITS, each in its own subfolder
    "<folder> NN" with its own samples and sound, a program (.xpm + WAVs), `per_kit` patterns (.mid + .mpcpattern)
    and loops/ as audio previews that use exactly the kit's sounds."""
    try:
        rng = random.Random()
        os.makedirs(folder, exist_ok=True)
        open(os.path.join(folder, samples.EXPORT_MARK), "w").close()
        name = os.path.basename(folder)
        first = len([d for d in os.listdir(folder) if os.path.isdir(os.path.join(folder, d))]) + 1 if export else \
            len([f for f in os.listdir(folder) if f.endswith(".wav")]) + 1
        for ki in range(count if export else 1):
            kdir = os.path.join(folder, "%s %02d" % (name, first + ki)) if export else folder
            loops = os.path.join(kdir, "loops") if export else folder
            os.makedirs(loops, exist_ok=True)
            sound = gen.random_sound(rng) if export else None
            kit, auto_pools = {}, LIB.by_kind() if auto else {}
            for k in gen.KINDS:  # this kit's samples: the one loaded by hand, else any of that kind from the folder, else a synth hit
                own = auto_pools.get(ROWKIND.get(k, k))
                kit[k] = (pools.get(k) or [None])[0] or (rng.choice(own) if export and own else None)
            for i in range(per_kit if export else count):
                body = gen.random_settings(rng, c, sound)
                for k in body["rows"]:
                    body["rows"][k]["pool"] = ([kit[k]] if kit[k] else []) if export else pools.get(k, [])
                body["auto"] = auto and not export
                p, seed = settings(body), rng.randrange(1, 10**6)
                g, fname = render_loop(seed, p)
                out = loop_name(rng, loops, p)
                shutil.copy(os.path.join(OUT, fname), os.path.join(loops, out + ".wav"))
                if export:
                    mpc.write_pattern(os.path.join(kdir, "patterns"), out, g, p["bpm"], p["num"], p["den"])
                BATCH["files"].append(os.path.relpath(os.path.join(loops, out + ".wav"), folder))
                BATCH["done"] += 1
            if export:
                BATCH["programs"].append(export_kit(kdir, p, kit))
        BATCH["state"] = "done"
    except Exception as e:
        BATCH.update(state="error", error=str(e))


def export_kit(folder, p, kit):
    """Write the drum program for the settings p of this batch: a sample's WAV is the same tuned/shortened copy the loops
    played; an instrument without a sample is one rendered synth hit."""
    kitp = gen.generate(1, p)["kit"]
    wavs = {}
    for k in gen.KINDS:
        if kit[k]:
            wavs[k] = (samples.prepare(kit[k], p["rows"][k]["tune"], p["rows"][k]["decay"], PREP), os.path.splitext(os.path.basename(kit[k]))[0])
        else:
            tmp = os.path.join(OUT, "kit-%s-%d.wav.part" % (k, os.getpid()))
            render_loop_wav(tmp, {"events": [[0.0, ":" + k, 0.9, 0.5]], "kit": kitp})
            wavs[k] = (tmp, "synth")
    path = mpc.write_program(folder, os.path.basename(folder), wavs)
    for k, (src, _) in wavs.items():
        if src.endswith(".part"):
            os.remove(src)
    return path


def settings(body):
    """Trust boundary: every value from the page is clamped to a sane range or replaced by its default."""
    d, rows = gen.DEFAULTS, body.get("rows")
    rows = rows if isinstance(rows, dict) else {}
    den = body.get("den")
    num = lambda k, lo, hi: clamp(body.get(k), lo, hi, d[k])
    p = {"num": int(num("num", 1, 16)), "den": den if den in (2, 4, 6, 8, 12, 16) else d["den"], "bars": int(num("bars", 1, 4)),
         "bpm": round(num("bpm", 50, 160)), "loose": num("loose", 0, 1), "swing": num("swing", 0, 0.6),
         "kick": num("kick", 35, 80), "snare": num("snare", 120, 320), "hatlen": num("hatlen", 0.4, 2.5), "var": num("var", 0, 1),
         "comp": num("comp", 0, 1), "drive": num("drive", 0, 1), "snap": num("snap", 0, 1), "tight": num("tight", 0, 1),
         "variety": num("variety", 0, 1), "auto": body.get("auto", True) is not False, "rows": {}, "pools": {}, "edits": {}}
    p["den"] = int(p["den"])
    spec = {"dens": (0, 1), "vol": (0, 1.5), "pan": (0, 1), "vrange": (0, 1), "prange": (0, 1), "vseed": (0, 10**6), "pseed": (0, 10**6), "sseed": (0, 10**6),
            "decay": (0, 1), "tune": (-12, 12), "snap": (0, 1), "roll": (0, 1)}
    for k, dv in d["rows"].items():
        got = rows.get(k) if isinstance(rows.get(k), dict) else {}
        p["rows"][k] = {f: (int if f.endswith("seed") else float)(clamp(got.get(f), lo, hi, dv[f])) for f, (lo, hi) in spec.items()}
        pool = got.get("pool")  # sample files for this instrument: [the one loaded, similar ones...]; only known files are accepted
        p["pools"][k] = [x for x in pool[:40] if usable(x)] if isinstance(pool, list) else []
    edits = body.get("edits")
    for k in d["rows"]:
        ops = edits.get(k) if isinstance(edits, dict) else None
        if isinstance(ops, list):
            p["edits"][k] = [op for op in ops[:200] if isinstance(op, list) and 2 <= len(op) <= 3 and op[0] in ("mv", "add", "del")
                             and all(isinstance(x, int) and not isinstance(x, bool) for x in op[1:])]
    return p


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=ROOT, **k)

    def translate_path(self, path):
        if path.startswith("/out/"):  # served from OUT, wherever it is; basename blocks any ../
            return os.path.join(OUT, os.path.basename(urllib.parse.unquote(path.split("?")[0])))
        return super().translate_path(path)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/api/scan":
            return self.reply(LIB.status)
        if path == "/api/batch":
            return self.reply(BATCH)
        if path in ("/", "/index.html") or (path.startswith("/out/") and path.endswith(".wav")):
            return super().do_GET()
        self.send_error(404)

    def reply(self, data, code=200):
        data = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        route = self.path.split("?")[0]
        if route not in ("/api/loop", "/api/scan", "/api/similar", "/api/upload", "/api/batch", "/api/pick"):
            return self.send_error(404)
        try:
            n = int(self.headers.get("Content-Length", 0))
            if n > (10 * 2**20 if route == "/api/upload" else 262144):
                raise ValueError("request too large")
            raw = self.rfile.read(n)
            if route == "/api/upload":
                return self.reply(self.upload(raw, urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get("name", ["sample"])[0]))
            body = json.loads(raw or b"{}")
            if not isinstance(body, dict):
                raise ValueError("body must be a JSON object")
            if route == "/api/pick":
                return self.reply({"path": pick_folder("Folder to save the batches in" if body.get("what") == "output" else "Folder with your drum samples (subfolders are included)")})
            if route == "/api/scan":
                LIB.scan(str(body.get("root", "")))
                return self.reply(LIB.status)
            if route == "/api/similar":
                return self.reply(self.similar(body))
            if route == "/api/batch":
                return self.reply(self.start_batch(body))
            seed = int(body["seed"]) if body.get("seed") not in (None, "") else random.randrange(10**6)
            g, _ = render_loop(seed, settings(body))
            data, code = g, 200
        except (ValueError, TypeError, KeyError, AttributeError) as e:  # json.JSONDecodeError is a ValueError
            data, code = {"error": "bad request: %s" % e}, 400
        except Exception as e:
            data, code = {"error": str(e)}, 500
        self.reply(data, code)

    def upload(self, raw, name):
        """Store a sample the user picked in the page; it must decode as audio."""
        os.makedirs(UPLOADS, exist_ok=True)
        ext = os.path.splitext(name)[1].lower()
        if ext not in samples.EXT:
            raise ValueError("not an audio file: %s" % name)
        path = os.path.join(UPLOADS, hashlib.md5(raw).hexdigest()[:12] + ext)
        with open(path, "wb") as f:
            f.write(raw)
        if samples.decode(path, samples.SR, samples.MAX_SECS + 0.5) is None:
            os.remove(path)
            raise ValueError("cannot read audio from %s" % name)
        return {"path": path, "name": os.path.basename(name)}

    def similar(self, body):
        path = body.get("path")
        if not usable(path):
            raise ValueError("unknown sample")
        vec = (LIB.files.get(path) or {}).get("v") or samples.analyse(path)
        if vec is None:
            raise ValueError("cannot analyse that sample (too long or silent)")
        found = LIB.similar(vec, int(clamp(body.get("n"), 1, 40, 24)), exclude=(path,), kind=samples.kind_of(path, vec))
        return {"similar": [{"path": p, "name": os.path.basename(p), "dist": d} for p, d in found]}

    def start_batch(self, body):
        if BATCH["state"] == "running":
            raise ValueError("a batch is already running")
        export = bool(body.get("export"))
        count = int(clamp(body.get("count"), 1, 50 if export else 200, 10))  # kits when exporting, else loops
        per_kit = int(clamp(body.get("per_kit"), 1, 32, 4))
        folder = re.sub(r"[^\w .-]", "_", str(body.get("folder") or "")).strip(". ") or "loopmaker-batch"
        pools, use = {}, bool(body.get("samples"))
        if use:  # rows -> pool lists, only when the page asks for samples
            raw = body["pools"] if isinstance(body.get("pools"), dict) else {}
            pools = {k: [x for x in (raw.get(k) or [])[:40] if usable(x)] for k in gen.KINDS if isinstance(raw.get(k), list)}
        root = os.path.expanduser(str(body.get("root") or "").strip()) or BATCH_ROOT
        if not (os.path.isdir(root) and os.access(root, os.W_OK)):
            raise ValueError("cannot save there: %s is not a folder you can write to" % root)
        folder = os.path.join(os.path.abspath(root), folder)
        BATCH.update(state="running", done=0, total=count * per_kit if export else count, dir=folder, files=[], error=None, programs=[])
        threading.Thread(target=run_batch, args=(count, per_kit, folder, batch_constraints(body.get("constraints")), pools, use, export), daemon=True).start()
        return BATCH

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    start = int(os.environ.get("PORT", 8791))
    for port in range(start, start + 9):  # an older copy may still hold the port
        try:
            httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
            break
        except OSError:
            continue
    else:
        raise SystemExit("no free port in %d-%d" % (start, start + 8))
    print("http://localhost:%d" % port, flush=True)
    httpd.serve_forever()
