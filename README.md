# loopmaker

![Loopmaker](docs/screenshot.png)
Endless drum loops with loose timing, and a fast way to get lots of ready-to-play drum kits: point it at a folder of your samples (or use the built-in synth drums, also as a backup for any instrument your folder lacks), audition kits in the browser, then export a batch of MPC kits with patterns.

**Run:** needs Python 3 with numpy, plus ffmpeg (decodes your samples). `python3 -m pip install numpy`, then `python3 server.py` and open the URL it prints (8791, or the next free port).

**Quick start**
1. Press **play**: a beat loops, and after *repeats* times a new one follows, endlessly. **New loop** jumps to a new beat now; *repeats = 0* holds the current beat.
2. Click a step to add or remove a hit, drag a hit to move it. Sliders change the sound live; ⚄ re-rolls an instrument's random level or pan.
3. Samples: *choose folder* (kicks, snares, hats... anywhere inside it). New beats then come with a new kit from it; tick *keep this kit* to keep the samples while beats change, and use *⚄ sample* on one instrument to swap only that one.
4. MPC: under Batch, *make batch*. Kits (drum program + samples + patterns) are written to the `batches` folder next to the app (or the folder you pick under *save in*); copy it to the MPC's drive.

- `gen.py` polygon rhythms + loose timing + per-row density/volume/pan → events; `render.py` numpy drum voices, sample playback and master chain → WAV; `server.py` glue; `index.html` UI.
- Rendered loops are kept in `out/` (named by seed + settings hash; same settings = same loop).
- Per row: density, level (+ dice & range), pan (+ dice & range). Dice only re-roll per-step level/pan, never the pattern. Click a step to add/remove a hit, drag to move it (edits belong to the held loop).
- Meter: any n/2, n/4, n/8, n/16 (bars 1/2/4, max 128 steps). Sound: compression, drive, snap, tightness (`render.py`).
- Tests: `tests/run.sh` (Python unittest + node:test with Playwright; the browser tests need `playwright-core` and a Chromium, see `tests/test_ui.mjs`).

## Samples and batch
- SAMPLES: type a folder, "scan folder" (cached in `.work/library.json`; rescans only changed files). "load sample..." on an
  instrument uploads a file; the most similar one-shots in the scanned folder join its pool, and each loop picks one by its
  seed ("sample variety" = how often a similar one replaces the loaded one). Tune and decay apply to samples too.
- BATCH: choose meters, bars, tempo/density/looseness/swing/hat-roll/variety ranges and a folder name; wavs go to
  `batches/<folder>` inside the app folder (the page's *save in* changes it; `LOOPMAKER_BATCH_ROOT` changes the default).

## Folder to beats, and MPC export
- Scan a folder of one-shots (kicks, snares, hats...): each is sorted by its file/folder names (kick, bd, snare, hihat,
  open hat, clap, rim ...), or by how it sounds if the names say nothing. "build kits from this folder" then gives every
  loop a random sample of the right kind per instrument; kinds with no samples stay synth drums.
- BATCH with "MPC kit + patterns" writes ONE folder: `<name>.xpm` (drum program, pads A01-A07 = kick, snare, ghost, clap,
  rim, hat, ohat on notes 36-42, closed hat chokes open hat) + its WAVs, `patterns/3-4_84bpm_otter7.mid` (tempo and loop length) and
  `.mpcpattern` (same name, so a loop, its pattern and its preview match), and `loops/` previews that use exactly the kit's sounds. Copy the folder to the MPC drive.
- Written from MPC Software 2.x/3.x file structure (public example programs); not verified on hardware.
