# CBL Stems

A local, RipX-style stem separator and practice tool for church use. Songs are split into vocals, bass, drums, guitar, piano and other on your own computer, (guitar and keys can be split further), then played back in a mixer in your browser, with the beat grid, BPM, key and chords, loops, slow-down, a click, a cifra and a piano roll.

**Status: M6, packaged as a Mac app and a Windows installer.** Import songs, separate them, play the stems with volume/pan/mute/solo, see bars, BPM, key and chords, loop sections, slow them down or change the key, make a cifra (lyrics with chords) as PDF or text, see each stem's notes on a piano roll (and as MIDI), export stems or your own mix, and download, add and compare separation models. The full plan is in [CLAUDE.md](CLAUDE.md), and progress is tracked in [NOTES.md](NOTES.md).

## Install the app (worship team)

Ask Reyffer for the file for your computer. Nothing to type; the first start downloads what it needs.

**Mac** (Apple Silicon: M1 or newer), `CBL-Stems-<version>-mac.zip`:
1. Double-click the zip, then drag **CBL Stems** into your Applications folder.
2. Open it. macOS says it can't check the app (it isn't from the App Store). Once only:
   - macOS 15 (Sequoia) or newer: click Done, open **System Settings > Privacy & Security**, scroll down to "CBL Stems was blocked" and click **Open Anyway**.
   - Older macOS: right-click (Control-click) the app, choose **Open**, then **Open** again.
3. Your browser opens and CBL Stems sets itself up: 5–15 minutes the first time (about 1 GB). The Welcome page then helps you download a model.

**Windows** (64-bit), `CBL-Stems-<version>-windows-setup.exe`:
1. Run it. If Windows says "Windows protected your PC", click **More info**, then **Run anyway** (once).
2. Next, then Finish (with "Start CBL Stems now" ticked). No administrator rights needed.
3. The first start downloads about 2.5 GB with an NVIDIA graphics card, 300 MB without (then separating runs on the processor: slower, but it works).

**Using it:** CBL Stems opens in its own window (an app window from Chrome or Edge; Edge is on every Windows PC; a Mac without Chrome gets a normal browser tab). Songs are kept in `Documents/CBL Stems` (changeable on the Models screen). **To stop it, close its window** (or press **Quit**): it stops 10 seconds later, or when a running separation has finished. To open it again, open the app; if it's already running, that just brings the window back. Prefer a browser tab? Untick *Open in its own window* on the Models screen.

**Updating:** from 0.9.1 on, CBL Stems checks for new versions by itself (when it starts, then every few hours; click the version number at the top right of the Library to check now). When there is one, the Library shows what's new and an **Update** button; then **Restart now** installs it (a minute or two). If an update fails to install, the app goes back to the version you had and says so. Now and then an update needs the new installer: the banner then links to it. Installing by hand also works: Mac: replace the app in Applications with the new one. Windows: Quit CBL Stems, run the new installer. Songs and models are kept either way.

**Uninstalling:** Mac: delete the app; the setup and models are in `~/Library/Application Support/CBL Stems` (several GB). Windows: Settings > Apps > CBL Stems > Uninstall (it asks whether to delete the setup and models too). Your songs folder is never deleted.

## Install from source (once; for development)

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

- **Library:** drop songs onto the page (or click to choose files). After an import you're asked which model, device and stems to use; the separation runs in the background with a progress bar and can be cancelled. **Search** finds songs by title or by any lyrics line (accents and capitals don't matter). **✎** next to a name renames it. The Key and BPM columns show the key and speed you last played a song at (e.g. `C major → D major`).
- **A song** is one screen: four tabs (**Stems**, **Piano roll**, **Scores**, **Chords**; keys 1 to 4), a **Practice** panel on the right (hide it with the button at the bottom right) and the transport at the bottom, which plays on whichever tab is open. The sun or moon at the top switches between light and dark.
- **Stems:** one track per stem with level, pan, mute (M) and solo (S; alt-click solos just that one), and buttons that open its notes or its score. **Split** opens a guitar or the keys into their instruments. Click a waveform to jump there. Zoom across and up and down with the buttons and sliders, the + − 0 keys, pinch or Cmd+scroll (across) and Option+scroll (up and down); *Grid* shows bars, beats or nothing. Click *Bars* to hide or show the bar numbers. In the overview at the bottom, click to go somewhere and drag the box to move along. Keys: Space play/pause, Home back to start, ← → 5 seconds, E export (all of them are listed in the Practice panel). Mixer settings are saved with the song.
- **Analysis** (runs by itself after separating): bars and beats, BPM, time signature, key and chords. The first analysis downloads the beat tracker (80 MB, once) and two chord models (about 40 MB, once). It also listens to the piano and bass notes as a clue for the chords; those don't show in the piano roll. Notes are only found when you ask (*Find notes*, or *Find the notes too* when separating).
- **Chords:** four chord finders, all changing chords on the beat. The menu on the chord row picks one per song: *Original*, *Original + notes* (the default: helped by the piano and bass notes), *Jiang* (a trained model that knows sus, 7ths, 9ths and slash chords like G/B) or *BTC* (another trained model, no slash chords). The chord strip and the cifra follow (a cifra you've edited keeps its chords until you press Reset chords). *N.C.* marks stretches with no chord (a riff played in unison). Songs analysed before get a *+ finders* button (only the chords are found again).
- **Key options** (the cog under Key): *Keep tone* (voices keep their natural colour on key changes) and *Drums keep pitch* (key changes leave the drums alone), both on; *High quality* (off by default): each key is also prepared with Rubber Band's best engine (like Elastique in Reaper), kept for next time; you hear the live version until it's ready, then it switches at the same spot. Exports follow the same options.
- **Practice:** drag along the bar numbers to loop a section (it snaps to bars or beats; hold Shift for no snap), slow it down to 25% (the buttons stop at 90, 75, 50 and 25%) without changing pitch, and turn on a click that follows the song's own beat. Keys: L loop on/off, A/B loop start/end at the playhead, [ and ] speed, C click.
- **Key change:** − / + next to Key (or the , and . keys), up to 6 semitones either way; the key, chords and cifra follow. *Back to …* returns to the song's own key or to 100%. Both are saved with the song.
- **Chords (cifra):** *Find lyrics* listens to the vocals stem (the first time it downloads the lyrics model, about 1.6 GB). *Lyrics* opens what was heard, in lines, to correct (or paste your own, as sung in this recording; `[Refrão]` lines become headings). Chords appear above the syllable where they're played; *Edit chords* lets you retype a line like `Can[C]tai que o Sal[G]vador`; *Reset chords* starts over; *Capo* for guitar shapes; then *PDF* or *Copy*.
- **Scores:** sheet music for the **vocals** (lead sheet: melody, lyrics from the cifra, chord names) and the **bass** (bass clef, written an octave up as usual; 5-string range), from the stem's notes and the song's beat grid. *Rhythm: Detailed / Simple / Very simple* rounds the rhythm off. It follows the key change and the time signature you pick; the gold cursor follows what you hear and clicking a note jumps there. *MusicXML* downloads it for MuseScore (free) to fix details; *Print or PDF* prints it. **Piano** is on a grand staff, **guitar** as rhythm slashes under the chord names, and bass can show a **Tab** (5-string) under the notation; *Bars per line* sets the layout.
- **Piano roll:** the notes of a stem. *Find notes* asks which tracks to find them for, and uses the preferred engine for each (MuScriptor medium; Basic Pitch for Other). Click a stem to show it, Shift-click to add a second one on top; click a note for its name and bar. **Note engines:** *Notes from* picks which engine's notes the stem shows, saved per song (*Basic Pitch*; *Transkun* for piano; *MuScriptor small/medium* for any stem). Picking one that hasn't run offers to run it (Transkun downloads 51 MB once; MuScriptor needs a Hugging Face login once: accept the licence on huggingface.co/MuScriptor/muscriptor-small and -medium, then `uvx hf auth login` in Terminal). **A/B** swaps back and forth (A/B), **Compare** draws a second engine outlined underneath (only the notes where they differ stand out), **Hear notes** plays the shown notes along with the song. MIDI export and the *Original + notes* chords use the chosen engine. **Chords:** click a chord in the row above the roll (or anywhere on the roll) to see its notes: they're outlined in gold, lit on the keyboard and named (e.g. *Badd9 (B C# D# F#)*), next to what the chord strip says; Esc closes it. Show the bass too for the best root; *Zoom window* lets you draw a box to zoom into, *Fit* shows every note; *MIDI* downloads the notes for your DAW.
- **Models** (button at the top): download, check, delete and choose the default model, and the device to separate on. *Add a model* takes any new model's `.yaml` + weights (files or links) and test-loads it. In a song, **A/B** (or X) switches between two separations at the same spot while playing.
- **Export:** your current mix as one stereo file (e.g. "everything but guitar"), or stem files, as 24-bit WAV or FLAC, for the whole song or a time range. Files go to the song's `exports` folder. **Advanced > Export for web** makes the song ready for the web version (below).

## The web version

For people who only need to play along: a website with the same four tabs, speed, key, loop and click, but no separating or editing. It's plain files, so any web hosting will do.

1. In a song: **Export > Advanced > Export for web**. *Try it here* shows the result on your own computer.
2. The first time, upload everything inside `Documents/CBL Stems/web` to a folder of your website. After that, upload only the new song's folder (`songs/<song>`) and `songs/songs.json`. After updating CBL Stems, export any song and upload `index.html` and `assets` again to update the site too.
3. Use the `https://` address: browsers only allow speed and key changes there.
4. **Set a password on that folder** in the hosting's control panel (often called *Directory privacy* or *Password protect*). Without one, anybody who has the address can listen to and download the stems.

To take a song off, delete its folder on the website and in `web/songs`. On hosting without PHP, also upload `songs/songs.json` after the next export.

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

## Making the Mac app and the Windows installer

1. Run the app once (`uv run cbl-stems app`) so `uv.lock` is up to date, and commit it. The installed apps set themselves up from exactly that lock.
2. Bump `version` in `pyproject.toml` (and `ui/package.json`) for a new release.
3. Build (on the Mac; the Windows installer needs NSIS: `brew install makensis` once):
   ```bash
   uv run python packaging/build.py            # both, into dist/
   uv run python packaging/build.py --mac      # or just one
   ```
   It checks that `uv.lock` matches `pyproject.toml`, downloads the `uv` tool for each platform (checksum checked), and writes `dist/CBL-Stems-<version>-mac.zip` and `dist/CBL-Stems-<version>-windows-setup.exe`. `dist/` and `build/` are ignored by git.
4. Publish it, so the installed apps offer it as an update (and the installers have a download link):
   ```bash
   uv run python packaging/release.py
   ```
   It signs the update with the release key and publishes the update package, the two installers and `latest.json` as a release of the public repo [communitybalondon/cbl-stems-releases](https://github.com/communitybalondon/cbl-stems-releases), using GitHub's `gh` tool (`gh auth login` once). The code repo stays private; the releases repo holds only these files.

The **release key** is made once with `uv run python packaging/release.py keygen` on the computer that publishes: the secret half stays in `~/.config/cbl-stems/release-key` (back it up, e.g. in a password manager; never share or commit it), the public half goes into `src/cbl_stems/update_key.txt` and is built into the app. The apps install only updates signed with it. Each version needs a section in `packaging/release-notes.md` (the app shows it next to Update); the build refuses to run without one.

How it works: the app contains only `uv`, the code and a launcher (`packaging/launcher.py`). On first start the launcher copies the code to the app's own folder, has uv install Python 3.13 and the packages from `uv.lock` (showing the progress in the browser), then starts the engine with the songs in `Documents/CBL Stems` and the models in the app's folder (`~/Library/Application Support/CBL Stems` or `%LOCALAPPDATA%\CBL Stems`). Logs are in `logs/` there.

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
- Packaging: [uv](https://github.com/astral-sh/uv) (Astral, MIT/Apache 2.0) inside the app; [imageio-ffmpeg](https://github.com/imageio/imageio-ffmpeg) (BSD) brings an ffmpeg binary (LGPL/GPL build); the Windows installer is made with [NSIS](https://nsis.sourceforge.io) (zlib).
- HTDemucs: [Demucs](https://github.com/adefossez/demucs) (Meta, MIT); Open-Unmix's Wiener filter copied in `src/cbl_stems/openunmix_filtering` (MIT).
- Lyrics: [faster-whisper](https://github.com/SYSTRAN/faster-whisper) (MIT) with OpenAI's Whisper large-v3-turbo weights (MIT). PDF: [ReportLab](https://www.reportlab.com/) (BSD).
- Note engines: [Transkun](https://github.com/Yujia-Yan/Transkun) (MIT), [MuScriptor](https://huggingface.co/MuScriptor/muscriptor-medium) (code MIT, weights CC BY-NC 4.0 with conditions each user accepts).
- Score: [alphaTab](https://github.com/CoderLine/alphaTab) (MPL-2.0, unmodified) with the [Bravura](https://github.com/steinbergmedia/bravura) music font (SIL OFL 1.1).
- Interface font: [Archivo](https://github.com/Omnibus-Type/Archivo) (SIL OFL 1.1).
- **Model weights have their own licences** (see `cbl-stems models`). Several are non-commercial only. That's fine for church use, but don't build anything commercial on them.
