# CBL Stems

A local, RipX-style stem separator and practice tool for church use. Songs are split into vocals, bass, drums, guitar, piano and other on your own computer, then played back in a mixer in your browser, with the beat grid, BPM, key and chords, loops, slow-down, a click, a cifra and a piano roll.

**Status: M5, model manager.** Import songs, separate them, play the stems with volume/pan/mute/solo, see bars, BPM, key and chords, loop sections, slow them down or change the key, make a cifra (lyrics with chords) as PDF or text, see each stem's notes on a piano roll (and as MIDI), export stems or your own mix, and download, add and compare separation models. The full plan is in [CLAUDE.md](CLAUDE.md), and progress is tracked in [NOTES.md](NOTES.md).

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
- **Song view:** one lane per stem with volume, pan, mute (M) and solo (S; alt-click solos just that one). Click a waveform to jump there. Zoom with − / + / Fit by the ruler, the + − 0 keys, or pinch / Cmd+scroll; scroll sideways to move along the song. Keys: Space play/pause, Home back to start, ← → 5 seconds, E export. Mixer settings are saved with the song.
- **Analysis** (runs by itself after separating): bars and beats, BPM, time signature, key and chords. The first analysis downloads the beat tracker (80 MB, once).
- **Practice:** drag on the ruler to loop a section (it snaps to bars or beats; hold Shift for no snap), slow it down to 50% without changing pitch, and turn on a click that follows the song's own beat. Keys: L loop on/off, A/B loop start/end at the playhead, [ and ] speed, C click.
- **Key change:** − / + next to Key (or the , and . keys), up to 6 semitones either way; the key, chords and cifra follow.
- **Cifra:** under the lanes. *Find lyrics* listens to the vocals stem (the first time it downloads the lyrics model, about 1.6 GB). *Lyrics…* opens what was heard, in lines, to correct (or paste your own, as sung in this recording; `[Refrão]` lines become headings). Chords appear above the syllable where they're played; *Edit chords* lets you retype a line like `Can[C]tai que o Sal[G]vador`; *Reset chords* starts over; *Capo* for guitar shapes; then *PDF* or *Copy text*.
- **Piano roll:** under the lanes. *Find notes* (a few seconds per stem). Click a stem to show it, Shift-click to add a second one on top; click a note for its name and bar; the slider (or Option+scroll, or pinch over the keyboard) zooms vertically, *Fit* shows every note, and the bar under the roll drags it taller; *MIDI* downloads the notes for your DAW.
- **Models** (button in the library): download, check, delete and choose the default model, and the device to separate on. *Add a model…* takes any new model's `.yaml` + weights (files or links) and test-loads it. In a song, **A/B** (or X) switches between two separations at the same spot while playing.
- **Export:** your current mix as one stereo file (e.g. "everything but guitar"), or stem files, as 24-bit WAV or FLAC, for the whole song or a time range. Files go to the song's `exports` folder.

To update: stop the app (Ctrl+C), `git pull`, then `uv run cbl-stems app` again (it installs anything new by itself). If the app is updated while running, the page tells you to restart it.

## Command line

```bash
uv run cbl-stems info                 # which devices it found (cuda / mps / cpu)
uv run cbl-stems models               # available models
uv run cbl-stems download             # downloads the default model (BS-RoFormer SW, ~700 MB)

# quick test on 30 seconds of a song
uv run cbl-stems separate "~/Music/song.wav" --duration 30

# whole song, forcing the CPU (to measure the slow path)
uv run cbl-stems separate "~/Music/song.wav" --device cpu

# beats, BPM, key and chords of a song already in the library
uv run cbl-stems analyse "falai"
uv run --with essentia cbl-stems analyse "falai" --compare-key   # every key method side by side
```

The stems go to `data/library/<song-name>/stems/<model-id>/` (inside the app folder) as 24-bit FLAC files. Next to them, `run.json` records the model, the device, the timings and a quality check.

### Using a different or newer model
The easiest way is the app's **Models** screen (download, or *Add a model…*). From the command line:
- **One already listed:** `uv run cbl-stems download <model-id>`, then add `--model <model-id>` when you separate. `uv run cbl-stems verify` checks the downloaded files; `uv run cbl-stems delete-model <model-id>` deletes one.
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
- `src/cbl_stems/beat_this`: [Beat This!](https://github.com/CPJKU/beat_this) (CPJKU, MIT; code and weights).
- Speed and key change: [Signalsmith Stretch](https://signalsmith-audio.co.uk/code/stretch/) (MIT), in the browser and via [python-stretch](https://github.com/gregogiudici/python-stretch) (MIT) for exports.
- Notes: [Basic Pitch](https://github.com/spotify/basic-pitch) (Spotify, Apache 2.0; model included in `src/cbl_stems/basic_pitch`). MIDI: [mido](https://github.com/mido/mido) (MIT).
- HTDemucs: [Demucs](https://github.com/adefossez/demucs) (Meta, MIT); Open-Unmix's Wiener filter copied in `src/cbl_stems/openunmix_filtering` (MIT).
- Lyrics: [faster-whisper](https://github.com/SYSTRAN/faster-whisper) (MIT) with OpenAI's Whisper large-v3-turbo weights (MIT). PDF: [ReportLab](https://www.reportlab.com/) (BSD).
- **Model weights have their own licences** (see `cbl-stems models`). Several are non-commercial only. That's fine for church use, but don't build anything commercial on them.
