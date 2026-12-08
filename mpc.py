"""MPC export: a drum program (.xpm, MPC Software 2.x/3.x) with its WAVs, and each beat as a pattern
(.mpcpattern) plus a standard MIDI file (.mid, which carries tempo and loop length), all under one folder.
Pad N plays gen.KINDS[N-1] on MIDI note 35+N (the MPC's default note map). The XML structure follows a program
saved by MPC software; mpc_template/ holds its fixed parts."""
import json, os, re, shutil, struct, wave
from xml.sax.saxutils import escape

import gen

PPQ = 960                       # MPC pulses per quarter note
HIT_LEN = PPQ // 8              # a drum hit's note length
HERE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mpc_template")
MUTE = {"hat": 1, "ohat": 1}    # the closed hat chokes the open hat
NOTE = {k: 36 + i for i, k in enumerate(gen.KINDS)}


def safe(s, n=28):
    return re.sub(r"[^\w .()-]+", "_", s).strip(" .")[:n] or "x"


def wav_frames(path):
    with wave.open(path) as w:
        return w.getnframes()


def program_xml(name, kit):
    """kit: instrument -> (sample name, frames). Instruments without a sample stay empty pads."""
    with open(os.path.join(HERE, "header.xml")) as f:
        head = f.read().replace("{NAME}", escape(name))
    with open(os.path.join(HERE, "instrument.xml")) as f:
        inst = f.read()
    top = max(gen.AMP.values())
    out = [head]
    for n in range(1, 129):
        k = gen.KINDS[n - 1] if n <= len(gen.KINDS) else None
        sample, frames = kit.get(k, ("", 0))
        vol = 0.707946 * (gen.AMP[k] / top) ** 0.5 if k else 0.707946   # 0.707946 = 0 dB; levels go by the square
        out.append(inst.replace("{N}", str(n)).replace("{SAMPLE}", escape(sample)).replace("{END}", str(max(0, frames - 1)))
                   .replace("{MUTE}", str(MUTE.get(k, 0))).replace("{VOL}", "%.6f" % vol))
    out.append("    </Instruments>\n    <PadNoteMap>\n")
    out += ["      <PadNote number=\"%d\">\n        <Note>%d</Note>\n      </PadNote>\n" % (n, 35 + n) for n in range(1, 129)]
    out.append("    </PadNoteMap>\n    <PadGroupMap>\n")
    out += ["      <PadGroup number=\"%d\">\n        <Group>0</Group>\n      </PadGroup>\n" % n for n in range(1, 129)]
    out.append("    </PadGroupMap>\n  </Program>\n</MPCVObject>\n")
    return "".join(out)


def write_program(folder, name, wavs):
    """wavs: instrument -> (source wav, label). Copies the WAVs next to the program and writes <name>.xpm."""
    kit = {}
    for k, (src, label) in wavs.items():
        sample = safe("%s-%s" % (k, label))
        shutil.copy(src, os.path.join(folder, sample + ".wav"))
        kit[k] = (sample, wav_frames(src))
    path = os.path.join(folder, safe(name, 60) + ".xpm")
    with open(path, "w", encoding="utf-8") as f:
        f.write(program_xml(safe(name, 60), kit))
    return path


def hits(g, bpm):
    """[(tick, instrument, velocity 0..1)] from a generated loop, micro-timing (swing, looseness) kept."""
    out = []
    for t, kind, amp, _pan in g["events"]:
        k = kind[1:]
        out.append((max(0, round(t * bpm / 60 * PPQ)), k, min(1.0, max(0.05, amp / gen.AMP[k]))))
    return sorted(out)


def loop_ticks(g, num, den):
    return g["steps"] // g["bar16"] * num * 4 * PPQ // den


def vlq(n):
    b = [n & 0x7F]
    while n >> 7:
        n >>= 7
        b.append(n & 0x7F | 0x80)
    return bytes(reversed(b))


def midi_file(h, bpm, num, den, length):
    """Type-0 MIDI file, drum channel 10; ends exactly at `length` ticks so the MPC reads the loop length."""
    ev = []
    for tick, k, vel in h:
        ev += [(tick, 1, 0x99, NOTE[k], max(1, round(vel * 127))), (min(tick + HIT_LEN, length), 0, 0x89, NOTE[k], 0)]
    ev.sort()
    tr = bytearray(b"\x00\xff\x51\x03" + round(60_000_000 / bpm).to_bytes(3, "big"))
    tr += b"\x00\xff\x58\x04" + bytes([num, {2: 1, 4: 2, 8: 3, 16: 4}.get(den, 2), 24, 8])
    last = 0
    for tick, _, status, note, vel in ev:
        tr += vlq(tick - last) + bytes([status, note, vel])
        last = tick
    tr += vlq(max(0, length - last)) + b"\xff\x2f\x00"
    return b"MThd" + struct.pack(">IHHH", 6, 0, 1, PPQ) + b"MTrk" + struct.pack(">I", len(tr)) + bytes(tr)


def mpcpattern(h):
    """The .mpcpattern JSON an MPC loads into a track (formatted like the MPC's own files). It does not carry the
    loop length: that comes from the track, so the .mid is the one to load when length matters."""
    def ev(type_, time, ln, one, two, mod_val):
        return ('            {\r\n                "type": %d,\r\n                "time": %d,\r\n                "len": %d,\r\n'
                '                "1": %d,\r\n                "2": %s,\r\n                "3": 0,\r\n                "mod": 0,\r\n'
                '                "modVal": %s\r\n            }') % (type_, time, ln, one, two, mod_val)
    events = [ev(1, 0, 0, 0, "0.0", "0.0"), ev(1, 0, 0, 32, "0.0", "0.0"), ev(1, 0, 0, 130, "0.787401556968689", "0.0")]
    events += [ev(2, tick, HIT_LEN, NOTE[k], repr(round(vel, 6)), "0.5") for tick, k, vel in h]
    return ('{\r\n    "pattern": {\r\n        "length": 9223372036854775807,\r\n        "events": [\r\n'
            + ",\r\n".join(events) + "\r\n        ]\r\n    }\r\n}\r\n")


def write_pattern(folder, base, g, bpm, num, den):
    h = hits(g, bpm)
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, base + ".mid"), "wb") as f:
        f.write(midi_file(h, bpm, num, den, loop_ticks(g, num, den)))
    with open(os.path.join(folder, base + ".mpcpattern"), "w", newline="") as f:
        f.write(mpcpattern(h))
