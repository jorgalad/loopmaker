"""Audio renderer (numpy): drum voices, sample playback and the master chain. Same design as the former CLM instruments:
HIT is a pitch-swept sine (body) + high-passed noise (air) + a 1.5 ms noise click (snap) on a squared decay; the BUS is
saturation, a fast feed-forward compressor and a soft ceiling. render(path, events, kit) writes a 16-bit stereo WAV."""
import wave, zlib
import numpy as np

SR = 44100
VERSION = 1  # part of a cached loop's file name: bump when the sound changes


def _hit(rng, dur, f0=100.0, f1=50.0, sweep=0.03, tone=1.0, noise=0.0, hp=2, click=0.0, amp=0.5):
    """One mono drum hit of `dur` seconds."""
    n = max(1, int(dur * SR))
    x = np.arange(n) / n                                    # 0..1 along the hit
    xs = np.minimum(1.0, x / min(0.99, sweep / dur))        # the pitch glide takes `sweep` seconds, then holds f1
    freq = f1 + (f0 - f1) * (4.0 ** (1.0 - xs) - 1.0) / 3.0   # fast glide first, then it settles on f1
    a = min(0.2, 0.0004 / dur)                              # 0.4 ms attack, then a linear fall
    env = np.where(x < a, x / a, (1.0 - x) / (1.0 - a)) ** 2
    nz = rng.uniform(-1, 1, n).astype(np.float64)
    nz = np.diff(nz, prepend=0.0)                           # one-zero (1, -1) high-pass
    nz2 = np.diff(nz, prepend=0.0) if hp > 1 else nz
    ck = max(1, int(0.0015 * SR))
    c = np.zeros(n)
    c[:min(ck, n)] = click * (1.0 - np.arange(min(ck, n)) / ck) * nz[:min(ck, n)]
    body = tone * np.sin(np.cumsum(2 * np.pi * freq / SR)) if tone else 0.0
    return amp * (env * (body + noise * nz2) + c)


def _voice(kind, rng, amp, kit):
    """The mono parts (offset seconds, samples) one drum kind is made of; every instrument's own settings are in kit['rows']."""
    row = kit.get("rows", {}).get(kind, (1.0, 1.0, kit.get("snap", 0.5)))
    tun, snap = row[1] if row[1] is not None else 1.0, row[2] if row[2] is not None else kit.get("snap", 0.5)
    kf, sf, hf = tun * kit.get("kick", 52.0), tun * kit.get("snare", 185.0), kit.get("hat", 1.0)
    dm = (row[0] if row[0] is not None else 1.0) * (1.5 - kit.get("tight", 0.5))   # tight 1 -> 0.5x decay, 0 -> 1.5x
    sw = 1.0 - 0.5 * snap
    h = lambda dur, **k: _hit(rng, dur, amp=k.pop("amp", amp), **k)
    if kind == "kick":
        return [(0, h(0.45 * dm, f0=kf * (2.5 + 2.5 * snap), f1=kf, sweep=0.05 * sw, tone=1.0, noise=0.0, click=0.5 * snap))]
    if kind == "snare":
        return [(0, h(0.22 * dm, f0=sf * 1.4, f1=sf, sweep=0.02 * sw, tone=0.5, noise=0.3 + 0.5 * snap, hp=1, click=0.8 * snap))]
    if kind == "ghost":
        return [(0, h(0.09 * dm, f0=sf * 1.4, f1=sf, sweep=0.015 * sw, tone=0.3, noise=0.3 + 0.4 * snap, hp=1, click=0.5 * snap))]
    if kind == "clap":
        bursts = [(k * 0.011, h(0.03 * dm, f0=0.0, f1=0.0, tone=0.0, noise=0.4 + 0.3 * snap, hp=1, amp=amp * 0.6)) for k in range(3)]
        return bursts + [(0.033, h(0.16 * dm, f0=0.0, f1=0.0, tone=0.0, noise=0.4 + 0.3 * snap, hp=1))]
    if kind == "rim":
        return [(0, h(0.05 * dm, f0=2.3 * sf, f1=2.0 * sf, sweep=0.005, tone=1.0, noise=0.15, hp=2, click=0.6 * snap))]
    if kind == "hat":
        return [(0, h(0.05 * hf * dm, f0=0.0, f1=0.0, tone=0.0, noise=0.3 + 0.3 * snap, hp=2))]
    if kind == "ohat":
        return [(0, h(0.28 * hf * dm, f0=0.0, f1=0.0, tone=0.0, noise=0.3 + 0.3 * snap, hp=2, amp=amp * 0.8))]
    raise ValueError("unknown drum " + kind)


def read_mono(path):
    """A prepared sample (mono 16-bit WAV written by samples.prepare)."""
    with wave.open(path) as w:
        if w.getsampwidth() != 2:
            raise ValueError("prepared sample is not 16-bit: " + path)
        x = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(np.float64) / 32768
        return x.reshape(-1, w.getnchannels())[:, 0]


def _sample(path, amp, dur):
    x = read_mono(path)
    n = len(x) if dur is None else min(len(x), max(16, int(dur * SR)))
    x = x[:n] * amp
    fade = max(1, min(n, int(0.008 * SR)))                  # a choked sample fades out over 8 ms
    x[n - fade:] *= np.arange(fade, 0, -1) / fade
    return x


def bus(l, r, comp, drive):
    """Master chain: saturation, fast peak compressor with make-up gain, soft ceiling at 0.8 (then x0.97)."""
    thr, ratio = 1.0 - 0.8 * comp, 1.0 + 7.0 * comp
    makeup = 1.0 / (thr + (1.0 - thr) / ratio)
    gd = 1.0 + 4.0 * drive
    l, r = l * gd / (1.0 + (gd - 1.0) * np.abs(l)), r * gd / (1.0 + (gd - 1.0) * np.abs(r))
    att, rel = 1 - np.exp(-1 / (0.001 * SR)), 1 - np.exp(-1 / (0.07 * SR))
    level, lv = 0.0, []
    for pk in np.maximum(np.abs(l), np.abs(r)).tolist():     # the level follower is recursive: no vector form
        level += (att if pk > level else rel) * (pk - level)
        lv.append(level)
    lv = np.array(lv)
    g = np.where(lv > thr, (thr + (lv - thr) / ratio) / np.maximum(lv, 1e-12), 1.0) * makeup
    out = []
    for ch in (l * g, r * g):
        a = np.abs(ch)
        u = (a - 0.8) / 0.2
        out.append(0.97 * np.sign(ch) * np.where(a > 0.8, 0.8 + 0.2 * u / (1.0 + u), a))
    return out


def render(path, events, kit):
    """events: (start s, ':kind', amp, pan 0..1[, dur s or None]) ; kit: gen's kit dict (+ 'samples': {kind: wav path}). Writes `path`."""
    kit = dict(kit)
    rng = np.random.default_rng(zlib.crc32(repr((events, sorted(kit.items(), key=str))).encode()))  # same loop, same noise
    samples = kit.get("samples", {})
    parts = []                                               # (start sample, mono, gain left, gain right)
    for e in events:
        t, kind, amp, pan = e[:4]
        dur = e[4] if len(e) > 4 else None
        kind = kind.lstrip(":")
        if kind in samples:
            voices = [(0.0, _sample(samples[kind], amp, dur))]
        else:
            voices = _voice(kind, rng, amp, kit)
            voices = [(o, v) for o, v in voices]
        for off, v in voices:
            parts.append((int(round((t + off) * SR)), v, (1.0 - pan) * 2.0, pan * 2.0))
    total = max((s + len(v) for s, v, _, _ in parts), default=SR // 10)
    mix = np.zeros((2, total))
    for s, v, gl, gr in parts:
        mix[0, s:s + len(v)] += v * gl
        mix[1, s:s + len(v)] += v * gr
    l, r = bus(mix[0], mix[1], kit.get("comp", 0.5), kit.get("drive", 0.0))
    pcm = np.clip(np.stack([l, r], 1), -1, 1)
    with wave.open(path, "wb") as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes((pcm * 32767).round().astype("<i2").tobytes())
    return path
