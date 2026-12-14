# NOTES

## Where we are: M0 (engine spike), code done, waiting on real-hardware runs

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

### Next: run these on the Mac (M4 Pro)
```bash
uv run cbl-stems info
uv run cbl-stems download                                   # BS-RoFormer SW, ~700 MB
uv run cbl-stems separate "path/to/song.wav"                 # Apple GPU
uv run cbl-stems separate "path/to/song.wav" --device cpu --duration 60
```
Then listen to the stems and fill in the table below. Use a real worship song with guitars, keys and vocals.

| Machine | Device | Model | Song length | Time | Speed | Residual | Notes |
|---|---|---|---|---|---|---|---|
| Mac M4 Pro | mps | bs-roformer-sw | | | | | |
| Mac M4 Pro | cpu | bs-roformer-sw | 60 s | | | | |
| Windows | cuda (RTX 2080) | bs-roformer-sw | | | | | |
| Windows | cpu | bs-roformer-sw | 60 s | | | | |

### Things to watch for in the first Mac run
- MPS: does it run, or fall back to CPU for some operations? (`PYTORCH_ENABLE_MPS_FALLBACK=1` is set, so it shouldn't crash.)
- RTX 2080 (8 GB): float16 is on automatically. If it runs out of memory, the retry should handle it. Note whether it happened.
- The first `uv sync` on Windows pulls the CUDA build of PyTorch (cu126). If it can't find one, change `cu126` to `cu128` in pyproject.toml.

### Known gaps (planned)
- HTDemucs (a fast, lower-quality model) needs the `demucs` package, which pins old PyTorch versions. Moved to M4.
- "other = mix minus the rest" for models without an "other" stem: not built yet.
- No `uv.lock` committed yet: the first `uv sync` on your Mac creates it. Commit that file.
