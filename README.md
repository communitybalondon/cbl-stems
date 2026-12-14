# CBL Stems

A local, RipX-style stem separator and practice tool for church use. Songs are split into vocals, bass, drums, guitar, piano and other on your own computer, then played back in a mixer in your browser. Later milestones add BPM/key detection, practice speed, loops and a piano roll.

**Status: M1, the player.** Import songs, separate them, play the stems with volume/pan/mute/solo, and export stems or your own mix. The full plan is in [CLAUDE.md](CLAUDE.md), and progress is tracked in [NOTES.md](NOTES.md).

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

## Use the app

```bash
uv run cbl-stems app
```
Your browser opens at `http://127.0.0.1:8765`. Keep the Terminal window open while you use it; press Ctrl+C there to stop. Nothing leaves your computer: the page is served by the engine running on your own machine.

- **Library:** drop songs onto the page (or click to choose files). After an import you're asked which model, device and stems to use; the separation runs in the background with a progress bar and can be cancelled.
- **Song view:** one lane per stem with volume, pan, mute (M) and solo (S; alt-click solos just that one). Click a waveform to jump there. Keys: Space play/pause, Home back to start, ← → 5 seconds, E export. Mixer settings are saved with the song.
- **Export:** your current mix as one stereo file (e.g. "everything but guitar"), or stem files, as 24-bit WAV or FLAC, for the whole song or a time range. Files go to the song's `exports` folder.

To update: `git pull`, then `uv run cbl-stems app` again (it installs anything new by itself).

## Command line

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

## Working on the browser app (only if you change it)

The app's source is in `ui/` (Vite + React + TypeScript). The built version is committed in `src/cbl_stems/web/`, so you don't need Node to use the app. After changing the UI:
```bash
cd ui
npm install          # once
npm run build        # rebuilds src/cbl_stems/web; commit the result
```
While developing, `npm run dev` gives live reload at http://localhost:5173 (with `uv run cbl-stems app` running alongside).

## Licences
- App code: MIT.
- `vendor/msst`: [ZFTurbo/Music-Source-Separation-Training](https://github.com/ZFTurbo/Music-Source-Separation-Training) (MIT).
- **Model weights have their own licences** (see `cbl-stems models`). Several are non-commercial only. That's fine for church use, but don't build anything commercial on them.
