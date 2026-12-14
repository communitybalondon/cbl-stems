# NOTES

## Where we are: M1 (player) done and tested on the Mac; M2 in progress

**Mac test (14 Dec 2026):** playback stays in sync, no glitches, solo/mute work, exported FLACs read fine in Reaper.

### M1 done (14 Dec 2026)
- `uv run cbl-stems app` starts the engine (FastAPI on 127.0.0.1:8765, or the next free port) and opens the browser.
- **Library:** drag-and-drop / file-picker import (audio, or video via ffmpeg), song status (not separated, queued, separating %, ready), remove (moves the song folder to `data/trash/`, nothing is deleted).
- **Separate dialog:** model (installed ones), device (auto / each found device), stems to keep. One job at a time in a background thread; progress, time left, device and cancel are pushed to the browser with Server-Sent Events. Jobs live in memory: closing the app stops a running job.
- **Song view:** one lane per stem (waveform, volume, pan, mute, solo), master volume, play/pause, back to start, click-to-seek, time ruler, keyboard shortcuts. A run selector when a song has several separations (excerpt runs are listed after full ones). Mixer settings save to `project.json` automatically.
- **Playback:** Web Audio, all stems started on the same audio-clock time. The `gain_db` from run.json is undone in the player so the stems add up to the original level. The AudioContext runs at the stems' sample rate, so nothing is resampled. FLAC is decoded by the browser; if it can't, the engine serves 32-bit float WAV instead.
- **Export:** the current mix (same maths as the player: dB faders, Web Audio's pan law, mute/solo) or chosen stems, 24-bit WAV/FLAC, whole song or a from-to range. Rendered by the engine from the FLAC stems, written to `<song>/exports/`, several files are also zipped for the browser download. If a file would clip it is turned down (the dialog says by how much). "Show in Finder/Explorer" button.
- Separation now takes `keep_stems` (unticked stems aren't written).
- Tests: `uv run pytest` (library, export maths, the web API with a fake separation; no model needed). 26 pass.

### Tested in Claude's cloud workspace (Linux, 2 CPU cores, headless Chrome)
- The Mac's 60 s "Falai Pelas Montanhas" stems: load, waveforms, play, mute/solo, mix export all work. **Browser memory: 127 MB for 6 stems × 60 s**, so a 5-minute song is about 600 MB, as predicted.
- Import of an 8 s clip through the page, separation with the 4-stem model on CPU (2 min), then opening it: works.
- Cancelling a running job works, but only takes effect after the current batch of chunks (slow on that machine, a second or two on the Mac).

### Owner's checklist for M1 (on the Mac)
1. `git pull`, then `uv run cbl-stems app` (the first start installs FastAPI etc. and updates `uv.lock`; commit that file).
2. The existing test song only has the 60 s CPU excerpt (it was written before the excerpt fix). In the library, click **Separate again…** to do the whole song on the Apple GPU from the app.
3. Play it with all 6 stems: does playback stay in sync, and does seeking/muting click or glitch?
4. Note the "Audio in browser memory" figure for a full song and how the Mac copes (Activity Monitor, the browser's memory). If it's a problem, M2 switches to streaming through an AudioWorklet.
5. Try Safari and Chrome (Safari is the one most likely to refuse FLAC; the WAV fallback should kick in, slower to load).
6. Export a mix "without guitar" and one stem; check they sound right in Reaper.

### Next: M2 (analysis + practice)
Beat grid/downbeats (Beat This!), BPM, key, bar/beat ruler, snap-to-beat A–B loop, speed change without pitch change (Signalsmith Stretch in an AudioWorklet). Plan it and confirm with the owner first.

---

## M0 (engine spike)

### Done
- Command line: `info`, `models`, `download`, `separate`, `add-model`, `set-default`.
- Model registry (built-in + your own), downloads with mirror fallback, resume and sha256 (pinned on first download).
- Chunked separation with progress, cancel, and out-of-memory retry (batch 1, then smaller chunks).
- Output: 24-bit FLAC per stem + `run.json` (timings, device, versions, residual check, anti-clip gain).
- Unit tests for the chunk/cross-fade maths (`uv run pytest`): the stems add back to the input exactly.
- **Decision: build on vendor/msst (submodule), not `audio-separator`.** New community checkpoints come out as MSST `.ckpt` + `.yaml`, so they work by adding them to the registry. We use MSST only to construct the model; inference is our own (progress/cancel/OOM).

### Test run (in Claude's cloud workspace: 2 CPU cores, no GPU)
| Model | Device | Audio | Time | Speed | Residual |
|---|---|---|---|---|---|
| bs-roformer-4stem-zfturbo | CPU, 2 cores | 20 s synthetic song | 361 s | 0.055x real time | -25.8 dB |

The stems looked right: bass in the bass stem, kick/hats in drums, pads in other, and silent vocals (there were none). That machine is very slow; your Macs and PCs will be much faster. BS-RoFormer SW could not be downloaded there (Hugging Face is blocked from that workspace), so **its first real test is on your Mac**.

### Mac results (14 Dec 2026): BS-RoFormer SW works on MPS and CPU
Song: "Falai Pelas Montanhas" (IBAB), MP3, 274.5 s. Owner's verdict: the stems sound about the same as MVSEP's results.
- Apple GPU: 123.5 s for the whole song (2.2x real time). Residual -32.3 dB.
- CPU (10 threads): 125 s for 60 s (0.48x real time), so a full song takes about 10 min. Residual -33.6 dB.
- Both runs turned the stems down 1.8 dB to avoid clipping (working as designed).
- Fixed after this test: a `--duration`/`--start` test used to overwrite the full-song stems. Excerpts now go to `stems/<model-id>__excerpt-<start>s-<length>s/`.
- Still to do for M0: the Windows CUDA + CPU runs.

### How the Mac test was run
```bash
uv run cbl-stems info
uv run cbl-stems download                                   # BS-RoFormer SW, ~700 MB
uv run cbl-stems separate "path/to/song.wav"                 # Apple GPU
uv run cbl-stems separate "path/to/song.wav" --device cpu --duration 60
```
Then listen to the stems and fill in the table below. Use a real worship song with guitars, keys and vocals.

| Machine | Device | Model | Song length | Time | Speed | Residual | Notes |
|---|---|---|---|---|---|---|---|
| Mac M4 Pro | mps | bs-roformer-sw | 274.5 s | 123.5 s | 2.22x | -32.3 dB | sounds like MVSEP |
| Mac M4 Pro | cpu (10 threads) | bs-roformer-sw | 60 s | 125.0 s | 0.48x | -33.6 dB | |
| Windows | cuda (RTX 2080) | bs-roformer-sw | | | | | |
| Windows | cpu | bs-roformer-sw | 60 s | | | | |

### Things to watch for in the first Mac run
- MPS: does it run, or fall back to CPU for some operations? (`PYTORCH_ENABLE_MPS_FALLBACK=1` is set, so it shouldn't crash.)
- RTX 2080 (8 GB): float16 is on automatically. If it runs out of memory, the retry should handle it. Note whether it happened.
- The first `uv sync` on Windows pulls the CUDA build of PyTorch (cu126). If it can't find one, change `cu126` to `cu128` in pyproject.toml.

### Known gaps (planned)
- HTDemucs (a fast, lower-quality model) needs the `demucs` package, which pins old PyTorch versions. Moved to M4.
- "other = mix minus the rest" for models without an "other" stem: not built yet.
