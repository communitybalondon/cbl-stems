# CBL Stems

A local, RipX-style stem separator and practice tool for church use. Songs are split into vocals, bass, drums, guitar, piano and other on your own computer. Later milestones add BPM/key detection, a piano roll and a mixer.

**Status: M0, engine test.** There's a command line only for now. The goal of M0 is to confirm that separation works on the Mac (Apple GPU), on CPU, and on Windows with an NVIDIA GPU, and to measure how long it takes. The full plan is in [CLAUDE.md](CLAUDE.md), and progress is tracked in [NOTES.md](NOTES.md).

## Install (once)

You need **git** and **uv** (uv is a fast Python installer).

**Mac**
```bash
brew install uv ffmpeg          # ffmpeg is optional: lets it open .m4a / video files
git clone --recursive https://github.com/communitybalondon/cbl-stems.git
cd cbl-stems
uv sync
```

**Windows** (PowerShell)
```powershell
winget install astral-sh.uv Gyan.FFmpeg
git clone --recursive https://github.com/communitybalondon/cbl-stems.git
cd cbl-stems
uv sync
```
On Windows, `uv sync` installs the NVIDIA (CUDA) build of PyTorch. That download is large, about 2.5 GB.

If you cloned without `--recursive`, run `git submodule update --init` once.

## Use

```bash
uv run cbl-stems info                 # which devices it found (cuda / mps / cpu)
uv run cbl-stems models               # available models
uv run cbl-stems download             # downloads the default model (BS-RoFormer SW, ~700 MB)

# quick test on 30 seconds of a song
uv run cbl-stems separate "~/Music/song.wav" --duration 30

# whole song, forcing the CPU (to measure the slow path)
uv run cbl-stems separate "~/Music/song.wav" --device cpu
```

The stems go to `data/library/<song-name>/stems/<model-id>/` (inside the app folder) as 24-bit FLAC files. Next to them, `run.json` records the model, the device, the timings and a quality check.

### Using a different or newer model
- **One already listed:** `uv run cbl-stems download <model-id>`, then add `--model <model-id>` when you separate.
- **Your own checkpoint** (any `.ckpt` + `.yaml` released for ZFTurbo's Music-Source-Separation-Training):
  ```bash
  uv run cbl-stems add-model --id my-model --architecture bs_roformer \
      --checkpoint ~/Downloads/model.ckpt --config ~/Downloads/config.yaml
  uv run cbl-stems set-default my-model      # optional
  ```
- **A brand-new architecture:** update the vendored separation code with `git -C vendor/msst pull origin main`.

Models live in `data/models`. The whole `data/` folder is ignored by git. Keep a backup of the ones you rely on, because hosting accounts disappear.

## Licences
- App code: MIT.
- `vendor/msst`: [ZFTurbo/Music-Source-Separation-Training](https://github.com/ZFTurbo/Music-Source-Separation-Training) (MIT).
- **Model weights have their own licences** (see `cbl-stems models`). Several are non-commercial only. That's fine for church use, but don't build anything commercial on them.
