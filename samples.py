"""Sample library: scan a folder for one-shots, describe each by a few spectral/envelope numbers, find the
ones most like a given sample, and prepare a tuned/shortened mono copy for the renderer to play. Needs numpy + ffmpeg."""
import hashlib, json, os, re, subprocess, threading, uuid, wave
from concurrent.futures import ThreadPoolExecutor

import numpy as np

EXPORT_MARK = ".loopmaker-export"  # dropped into every batch folder: a scan skips what this app made
EXT = (".wav", ".aif", ".aiff", ".flac", ".mp3", ".ogg", ".m4a")
SR = 22050          # analysis rate
MAX_SECS = 3.0      # longer files are loops/music, not one-shots
MAX_BYTES = 12 * 2**20
WEIGHTS = np.array([1.0, 1.5, 0.7, 1.5, 1.0, 0.8, 1.5, 1.0])  # length, decay, attack, centroid, rolloff, flatness, low, high


def decode(path, sr, secs):
    """Mono float32 samples, at most `secs` long, or None if ffmpeg cannot read the file."""
    p = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-t", str(secs), "-i", path, "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"],
                       capture_output=True, timeout=30)
    return np.frombuffer(p.stdout, dtype=np.float32).copy() if p.returncode == 0 and p.stdout else None


def trim_start(x, floor=0.01):
    """Drop leading silence (below 1% of the peak) so samples compare by their sound, not their padding."""
    hit = np.flatnonzero(np.abs(x) >= floor * np.abs(x).max())
    return x[max(0, hit[0] - 32):] if len(hit) else x


def features(x, sr=SR):
    """8 numbers: log length, log decay time, log attack, log centroid, log rolloff, flatness, low share, high share."""
    if x is None or len(x) < 256 or np.abs(x).max() < 1e-4:
        return None
    x = trim_start(x)
    hop = max(1, sr // 200)  # 5 ms envelope
    env = np.sqrt((x[:len(x) // hop * hop] ** 2).reshape(-1, hop).mean(1)) + 1e-9
    peak = env.max()
    t = lambda db: (np.flatnonzero(env > peak * 10 ** (db / 20))[-1] + 1) * hop / sr
    attack = (np.argmax(env) + 1) * hop / sr
    seg = x[:sr // 2] * np.hanning(min(len(x), sr // 2))
    mag = np.abs(np.fft.rfft(seg, 4096)) + 1e-9
    f = np.fft.rfftfreq(4096, 1 / sr)
    p = mag ** 2
    cent = (f * p).sum() / p.sum()
    roll = f[np.searchsorted(np.cumsum(p) / p.sum(), 0.85)]
    flat = np.exp(np.log(mag[1:]).mean()) / mag[1:].mean()
    return [float(np.log(t(-60) + 0.01)), float(np.log(t(-30) + 0.01)), float(np.log(attack + 0.002)),
            float(np.log(cent + 50)), float(np.log(roll + 50)), float(flat),
            float(p[f < 250].sum() / p.sum()), float(p[f > 4000].sum() / p.sum())]


def analyse(path):
    if os.path.getsize(path) > MAX_BYTES:
        return None
    x = decode(path, SR, MAX_SECS + 0.5)
    return None if x is None or len(x) > MAX_SECS * SR else features(x)


def prepare(path, tune, decay, outdir):
    """Mono 44.1 kHz 16-bit copy for the renderer: pitched by `tune` semitones, faded out sooner when decay < 0.5."""
    st = os.stat(path)
    key = hashlib.md5(("%s|%s|%s|%.3f|%.3f" % (path, st.st_mtime_ns, st.st_size, tune, decay)).encode()).hexdigest()
    out = os.path.join(outdir, key + ".wav")
    if os.path.exists(out):
        return out
    x = decode(path, 44100, MAX_SECS + 1)
    if x is None:
        raise ValueError("cannot read sample %s" % os.path.basename(path))
    x = trim_start(x)[:int(MAX_SECS * 44100)]
    r = 2 ** (tune / 12)
    if r != 1:
        x = np.interp(np.arange(0, len(x) - 1, r), np.arange(len(x)), x).astype(np.float32)
    m = 4 ** (2 * decay - 1)                 # same scale as the synth drums: 0.25x .. 4x, 0.5 = as recorded
    n = len(x) if m >= 1 else max(64, int(len(x) * m))
    fade = np.ones(len(x), np.float32)
    k = min(len(x), n)
    fade[:k] = 1.0 if m >= 1 else (1 - np.arange(k) / k) ** 1.5
    fade[k:] = 0
    fade[-min(len(x), 220):] *= np.linspace(1, 0, min(len(x), 220))  # 5 ms tail: no click
    x = x * fade
    # Level: peak 0.95, but never louder than RMS 0.25 (about -12 dBFS) over the first 250 ms, so a sustained or long sample
    # does not make the loop far hotter than the synth drums (a short click is unaffected).
    rms = float(np.sqrt((x[:11025] ** 2).mean())) if len(x) else 0.0
    x = x * min(0.95 / max(np.abs(x).max(), 1e-6), 0.25 / max(rms, 1e-6))
    os.makedirs(outdir, exist_ok=True)
    tmp = "%s.%s.part" % (out, uuid.uuid4().hex)  # unique: two requests may prepare the same sample at once
    with wave.open(tmp, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(44100)
        w.writeframes((x * 32767).astype("<i2").tobytes())
    os.replace(tmp, out)
    return out


# Which instrument a one-shot is: words in its file or folder names first, then (if those say nothing) how it sounds.
WORDS = {"ohat": ("openhat", "ohat", "ophat", "openhh", "oh", "open"), "hat": ("hihat", "hat", "hh", "chh", "closed", "cl"),
         "kick": ("kick", "kik", "bd", "bassdrum"), "snare": ("snare", "snr", "sd", "rimshot"), "clap": ("clap", "clp", "cp"),
         "rim": ("rim", "sidestick", "stick", "sst")}
ORDER = ("ohat", "hat", "kick", "snare", "clap", "rim")  # "open hat" must win over "hat"


def kind_by_name(path):
    tokens = re.split(r"[^a-z]+", " ".join(path.lower().split(os.sep)[-3:]).replace("hi hat", "hihat").replace("open hat", "openhat"))
    for kind in ORDER:
        if any(t == w or (len(w) > 3 and t.startswith(w)) for t in tokens for w in WORDS[kind]):
            return kind


def kind_by_sound(v):
    """Rough guess from features [log length, log decay, log attack, log centroid, log rolloff, flatness, low share, high share]."""
    decay, cent, flat, low, high = np.exp(v[1]), np.exp(v[3]) - 50, v[5], v[6], v[7]
    if low > 0.6 and cent < 500:
        return "kick"
    if high > 0.4 and cent > 3500:
        return "hat" if decay < 0.3 else "ohat"
    if flat > 0.02 and 800 < cent < 6000 and low < 0.3:
        return "snare"


# A real hit of this kind rings out within this many seconds (to -60 dB); anything longer is a loop, a tail or a pad
# and is left out of that kind's pool, so a 2 s loop is never played as a hat.
MAX_RING = {"kick": 2.5, "snare": 1.5, "hat": 0.6, "ohat": 2.0, "clap": 1.5, "rim": 0.8}


def kind_of(path, v):
    return kind_by_name(path) or kind_by_sound(v)


class Library:
    def __init__(self, store, exclude=()):
        self.store, self.lock = store, threading.Lock()
        self.exclude = [os.path.realpath(e) for e in exclude]   # the app's own output folders: never samples
        self.root, self.files = None, {}            # path -> {"m": mtime, "s": size, "v": features}
        self.status = {"state": "idle", "done": 0, "total": 0, "found": 0, "root": None}
        self.mean = self.std = None
        if os.path.exists(store):
            try:
                d = json.load(open(store))
                self.root, self.files = d["root"], d["files"]
                self._stats()
                self.status.update(root=self.root, found=len(self.files), kinds=self.counts())
            except (ValueError, KeyError, OSError):
                pass

    def counts(self):
        return {k: len(v) for k, v in self.by_kind().items()}

    def _stats(self):
        if len(self.files) >= 2:
            a = np.array([f["v"] for f in self.files.values()])
            self.mean, self.std = a.mean(0), a.std(0) + 1e-6

    def has(self, path):
        return path in self.files

    def by_kind(self):
        """instrument -> sorted sample paths found in the scanned folder."""
        if getattr(self, "_bk", (None,))[0] is not self.files:  # cached until a scan replaces the files
            out = {}
            for p, f in self.files.items():
                k = kind_of(p, f["v"])
                if k and np.exp(f["v"][0]) - 0.01 <= MAX_RING[k]:
                    out.setdefault(k, []).append(p)
            self._bk = (self.files, {k: sorted(v) for k, v in out.items()})
        return self._bk[1]

    def scan(self, root):
        """Start a background scan of `root`; unchanged files keep their cached description."""
        root = os.path.realpath(os.path.expanduser(root))
        if not os.path.isdir(root):
            raise ValueError("not a folder: %s" % root)
        with self.lock:
            if self.status["state"] == "scanning":
                raise ValueError("a scan is already running")
            self.status = {"state": "scanning", "done": 0, "total": 0, "found": 0, "skipped": 0, "root": root}
        threading.Thread(target=self._scan, args=(root,), daemon=True).start()

    def _scan(self, root):
        try:
            paths = []
            for d, dirs, fs in os.walk(root, followlinks=True):
                dirs[:] = [x for x in dirs if os.path.realpath(os.path.join(d, x)) not in self.exclude and not x.startswith(".")
                        and not os.path.exists(os.path.join(d, x, EXPORT_MARK))]
                paths += [os.path.join(d, f) for f in fs if f.lower().endswith(EXT) and not f.startswith(".")]
            self.status["total"] = len(paths)
            old = self.files if self.root == root else {}
            new = {}

            def one(p):
                try:
                    st = os.stat(p)
                    c = old.get(p)
                    v = c["v"] if c and c["m"] == st.st_mtime_ns and c["s"] == st.st_size else analyse(p)
                    if v:
                        new[p] = {"m": st.st_mtime_ns, "s": st.st_size, "v": v}
                    else:
                        self.status["skipped"] += 1   # too long (a loop, not a one-shot), silent, or not decodable
                except (OSError, subprocess.SubprocessError, ValueError):
                    self.status["skipped"] += 1
                self.status["done"] += 1
                self.status["found"] = len(new)

            with ThreadPoolExecutor(6) as ex:
                list(ex.map(one, paths))
            with self.lock:
                self.root, self.files = root, new
                self._stats()
            tmp = self.store + ".part"
            json.dump({"root": root, "files": new}, open(tmp, "w"))
            os.replace(tmp, self.store)
            self.status.update(state="done", kinds=self.counts())
        except Exception as e:  # shown to the user in the page
            self.status.update(state="error", error=str(e))

    def similar(self, vec, n, exclude=(), kind=None):
        """The n library samples nearest to feature vector `vec` (closest first), as [(path, distance)]. Only samples of the
        same instrument kind (when known) and of a length that kind can ring: never a bass note or a loop for a kick."""
        if self.mean is None:
            raise ValueError("scan a sample folder first")
        z = lambda v: (np.array(v) - self.mean) / self.std
        q = z(vec)
        out = sorted(((float(np.sqrt((WEIGHTS * (z(f["v"]) - q) ** 2).sum())), p) for p, f in self.files.items()
                      if p not in exclude and (kind is None or kind_of(p, f["v"]) == kind) and np.exp(f["v"][0]) - 0.01 <= MAX_RING.get(kind, 1.0)))
        return [(p, round(d, 3)) for d, p in out[:n]]
