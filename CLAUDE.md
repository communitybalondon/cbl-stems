# CBL Stems (working name): local stem separation + practice tool

## What this is
A RipX-style tool that runs on your own computer. You load a song and it is separated into stems (vocals, bass, drums, guitar, piano, other). After that you can:
- mix the stems (volume / mute / solo / pan),
- see the **BPM, beat grid and key**,
- see the **notes each stem plays on a scrolling piano roll**, to learn parts,
- slow down and loop sections for practice, and change the key,
- make a **cifra** (chord chart: lyrics with the chords above) as a PDF or text,
- export the stems and mixes.

The owner is a live sound engineer, not a full-time developer. He uses it to learn parts and to prepare songs and chords for the worship team. Keep the code simple and readable, avoid clever abstractions, and explain decisions briefly in plain language. **Separation and analysis run 100% locally. No cloud processing.**

Use is **non-commercial church use only**. It is just for the owner at first, and later maybe a few worship-team members.

## Decisions already made (don't revisit without asking)
- **Architecture:** a local **Python engine** (separation, analysis, file handling) plus a **browser UI** served by that engine at `http://127.0.0.1:<port>`. One command starts it and opens the browser.
- **Platforms:** macOS first (owner has an M4 Pro, 24 GB). Windows second (desktop with an NVIDIA RTX 2080, 8 GB VRAM). **CPU fallback is required**: slow is acceptable, failing is not.
- **Compute device order:** CUDA → Apple MPS → CPU. Detect automatically, allow manual override in settings, and show which device is in use.
- **Default model:** BS-RoFormer SW, 6 stems (bass, drums, other, vocals, guitar, piano).
- **Models are swappable and updatable** through a registry file (see below). Adding a new checkpoint for a supported architecture must need **no code changes**.
- **Piano roll is for viewing / learning only.** No editing notes in the audio (RipX's "audio editing") — out of scope. MIDI export of the detected notes is a nice-to-have.
- **Tempo:** detect a **beat grid with downbeats** (handles drifting/live tempo). BPM is shown as a summary, and loops/selection snap to beats/bars.
- **Practice features are in v1:** variable playback speed without pitch change, A–B loop, mute/solo.
- **Web version (owner, 25 Dec 2026):** read and play only, for team laptops that can't separate; static files on the church's own hosting, no accounts; only the owner uploads, only packages exported from the app; stems as 128 kbps MP3. Phones are rare, so the player loads whole stems.
- **Not in scope:** any link to the song database / Supabase.
- **Code lives on the church GitHub account** (`communitybalondon/cbl-stems`).

## Stack
- **Engine:** Python 3.11–3.13, managed with `uv`. In M1: FastAPI for HTTP, plus Server-Sent Events or WebSocket for job progress. PyTorch for the models.
- **Separation code (decided in M0):** ZFTurbo's *Music-Source-Separation-Training* (MSST) is pinned as a git submodule in `vendor/msst`. We use it **only to build the model from its .yaml**. Loading weights and the chunked inference are our own code (`separate.py`), so we have progress, cancel and out-of-memory retry. Why not `audio-separator`: new community checkpoints are released as MSST `.ckpt` + `.yaml` first, and MSST gets new architectures first. Updating it is `git -C vendor/msst pull`.
- **Beat/downbeat:** Beat This! (CPJKU, MIT), copied in without its torchaudio dependency; its peaks are cleaned up into a steady grid (see beats.py).
- **Key:** chroma + key-profile method (librosa) on the stems without drums. Check against Essentia's key extractor (AGPL, acceptable for private use; optional, `--compare-key`) and keep whichever is more accurate on the test songs.
- **Note transcription:**
  - **Built (M4): Spotify Basic Pitch for every pitched stem** (ONNX model copied in, runs on onnxruntime), with per-stem settings: bass and vocals cleaned to one note at a time (vocals also joined into sung notes); piano/guitar/other polyphonic.
  - Possible upgrades: the ByteDance piano model for the piano stem (weights on Zenodo; untested), a monophonic pitch tracker for vocals (torchcrepe needs torchaudio, avoided).
  - Run transcription on the *separated* stem, not the full mix.
- **UI:** Vite + React + TypeScript (same as CBL Loops). HTML Canvas for waveforms and the piano roll. Web Audio API for playback.
- **Time-stretch for practice speed:** Signalsmith Stretch (MIT, npm `signalsmith-stretch`, runs in an AudioWorklet). One node with 2 channels per stem. The same library can do pitch-shift later for key change.

## Code map (0.13.1)
```
src/cbl_stems/
  cli.py          command line: app, info, models, download, separate, analyse, notes, add-model, set-default,
                  verify, delete-model
  server.py       FastAPI app for the browser UI (/api/...), serves the built UI from web/
  library.py      song folders: import, list, runs, project.json, remove (to data/trash)
  jobs.py         job queue: separations/analysis one at a time in one thread, model downloads/adds in a second
                  (progress, ETA, cancel)
  export.py       stem/mix export (same mixing maths as the browser player)
  web_export.py   Export for web: a song as a folder of MP3s and JSON, plus the website around it (songs folder/web/)
  web_player/     the BUILT web version (committed; same source as web/, `vite build --mode web`)
  analysis.py     analysis.json: beat grid, BPM, time signature, key, chords (runs after each separation)
  beats.py        Beat This! wrapper: our own log-mel (no torchaudio), chunked inference, grid clean-up (DP + bar Viterbi)
  beat_this/      Beat This! model + post-processing, copied (MIT, commit b95c8ab); stable, so not a submodule
  chords.py       chord detection on the beat grid (chroma templates + bass + Viterbi), v1
  chord_engines.py the trained chord finders (Jiang, BTC): weights download (pinned commits + SHA-256),
                  full mix -> per-frame chord scores -> Viterbi with changes only on beats; names
  chord_models/   Jiang 2019 (jiang/, MIT, commit 481f4ce) and BTC (btc/, MIT, commit 2682317), inference code only
  note_engines.py note engines for the piano roll (M7); MuScriptor from a shared file or an HF token (0.9.5): Basic Pitch (notes.py), Transkun, ByteDance, Aria-AMT (piano), MuScriptor
                  small/medium/large; notes/<engine>/<stem>.json next to Basic Pitch's notes/<stem>.json, choice per
                  stem in notes/choice.json; notes/for-chords/: found only as a clue for the chords, never shown.
                  Notes are found only when the user asks (FindNotesDialog.tsx, or a tick box when separating)
  note_models/    Transkun 2.0.1 (transkun/, MIT), MuScriptor 0.4.0 (muscriptor/, code MIT, weights CC BY-NC),
                  ByteDance piano (bytedance/, MIT, weights CC BY), Aria-AMT (aria_amt/, Apache 2.0, weights CC BY-NC-SA),
                  inference code only (no torchaudio, no beat-this)
  pitch_hq.py     high-quality key change: Rubber Band R3 renders of a run's stems per key (pylibrb, GPL),
                  cached in <song>/pitched/<run>/<tag>/; job kind "pitch"; also used by exports
  score.py        sheet music (M8): notes on the beat grid -> MusicXML (rhythm, ties, key, chords, lyrics)
  music.py        note/key/chord names and transposition (same rules as ui/src/music.ts)
  lyrics.py       lyrics with word times: faster-whisper on the vocals stem (run in a child process),
                  and lining up pasted lyrics with the sung words
  cifra.py        cifra.json (chords placed on syllables) + plain text + A4 PDF (reportlab)
  notes.py        notes per stem (Basic Pitch) with per-stem clean-up; MIDI export (mido)
  basic_pitch/    Basic Pitch's ONNX model + note code, copied (Apache 2.0; package needs old TensorFlow)
  web/            the BUILT browser app (committed, so users don't need Node)
  separate.py     chunked inference (demix) + a full file-in/stems-out job + run.json report
  split.py        split the guitar / the keys further (M9): one model per instrument + ratio mask; parts in
                  stems/<run>/parts/<group>/
  msst_bridge.py  builds a model from vendor/msst; safe weight loading
  registry.py     reads models/registry.yaml + the user's registry.local.yaml
  model_manager.py  the Models screen: status, check, delete, add a model (files or links, test-loaded)
  settings.py     data/settings.json (the device for new separations)
  openunmix_filtering/  Open-Unmix's Wiener filter, copied (MIT): HTDemucs needs it, the package needs torchaudio
  downloads.py    downloads with mirrors, resume and sha256 checks
  audio_io.py     reads any audio (soundfile, ffmpeg fallback), writes 24-bit FLAC
  devices.py      cuda -> mps -> cpu
  updates.py      the packaged app's updates: checks the signed latest.json on the releases repo, downloads +
                  checks + unpacks the update into <support>/updates/<v>/ (the launcher installs it on restart)
  ed25519.py      Ed25519 signatures in plain Python (checks updates; release.py signs with it)
  update_key.txt  the release key's public half (made by release.py keygen; the secret stays on the Mac)
  paths.py        data/ inside the app folder (override with CBL_STEMS_HOME / _MODELS / _SETTINGS); ffmpeg; packaged()
packaging/             the Mac app + Windows installer (M6)
  launcher.py          what the app runs: first-start setup with uv (progress page), starts/restarts the engine;
                       runs the newest of its own code and downloaded updates, goes back if an update fails
  build.py             builds dist/CBL-Stems-<v>-mac.zip, -windows-setup.exe (bundles uv), -update.zip, -notes.md
  release.py           keygen (once) / signs latest.json and publishes a release to cbl-stems-releases with gh
  release-notes.md     what each version brings (shown next to the app's Update button; needed by build.py)
  windows/*.nsi        NSIS: installer + the small "CBL Stems.exe" the shortcuts start
  assets/, make_icon.py  the icon (icon-source.png -> .icns, .ico, ui/public/icon-*.png)
models/registry.yaml   built-in model list
vendor/msst            submodule, pinned
tests/                 pytest (no model weights needed)
ui/                    browser app source (Vite + React + TS); `npm run build` writes src/cbl_stems/web
  src/player.ts        Web Audio playback: buffer sources at 100%, otherwise Signalsmith Stretch (one node for
                       the pitched stems, one for the drums so key changes can skip them; Keep tone = formant
                       compensation); useBaked() swaps in high-quality renders; A-B loop; click scheduler
  src/styles.css       the whole look: colours for light and dark at the top, as CSS variables; fonts/ holds Archivo (OFL)
  src/theme.ts         light / dark (data-theme on <html>, remembered; index.html sets it before the first paint);
                       cssColour("--lane") for canvases; stem colours per theme are in api.ts
  src/SongView.tsx     a song: header with the four tabs, the open tab, Practice panel, Transport. The player, zoom and
                       keyboard live in Mixdesk; TabView keeps opened tabs in place, hidden and not re-rendered
  src/web.ts           the web version's "engine": answers the same /api addresses from the exported files (localStorage
                       for what people change); request.tsx has WEB (true in that build), request() and FileLink.
                       New /api reads used by the song page need an answer in web.ts too; hide editing with WEB
  src/Header.tsx (every page), TimeBar.tsx (grid + zoom, for Stems and Piano roll), Transport.tsx (play, clock, whole-song
  overview, key/tempo/time), Practice.tsx (speed, key, loop, click), Icons.tsx,
  src/Library.tsx, SeparateDialog.tsx, Ruler.tsx (bars + loop, chords), Waveform.tsx (also the grid lines), ExportDialog.tsx,
  CifraPanel.tsx (cifra view/editor), PianoRoll.tsx (canvas piano roll + chord inspector + note engines), ScorePanel.tsx (alphaTab score + cursor), Models.tsx (Models screen + Add a model),
  Welcome.tsx (packaged app's first start + songs folder), lifecycle.ts (Quit / Restart), music.ts (transposition),
  panels.ts (how the song page was left: tab, panel, grid, track height), tracks.ts (groups and parts: the same rules as library.py/export.py),
  SplitDialog.tsx
```

### How the app fits together
- The browser talks to the engine with plain JSON over `/api/...`. Job progress comes over Server-Sent Events (`/api/events`), sent whenever the job list changes.
- Stems are fetched as FLAC and decoded by the browser (`/api/songs/<slug>/runs/<run>/<stem>.flac`); `.wav` is a fallback for browsers that can't decode FLAC.
- The player undoes the run's `gain_db`. Faders go from -60 dB (= off) to +6 dB; pan uses Web Audio's StereoPannerNode, and `export.apply_pan` copies its maths so exports match what you hear.
- Analysis times are song times; a test-excerpt run is shifted by its start (`run.start`) in the UI.
- Practice settings (loop, snap, speed, key change, click, metre, capo) live in `project.json` under `ui`.
- Key change: the player uses the Signalsmith node whenever speed ≠ 100% or key ≠ 0; exports use the
  same library in Python (`python-stretch`), all stems in one multichannel pass.
- Cifra: `lyrics.json` (Whisper words + any pasted lyrics) and `cifra.json` (chords in the ORIGINAL key;
  transpose/capo applied when shown or exported). Edits set `"edited": true`; only Rebuild replaces them.
- **Packaged app (M6):** the launcher sets `CBL_STEMS_PACKAGED=1` and the folders; the engine then shows the Welcome page (until `welcome_done`), a Quit button, and the songs folder setting. Exit code 3 from `cbl-stems app` = "restart me". Since 0.7 it opens in a Chrome/Edge app window (own profile in `<support>/window`; a tab if neither is installed), and closing the last window quits after 10 s once no job is running (`server.PageWatch`, counted from `/api/events` connections). The app installs from `uv.lock` with `--frozen`, so **commit an up-to-date uv.lock before building** (build.py checks it).
- **After changing anything in `ui/`, run `npm run build` and commit `src/cbl_stems/web`** (the owner only does `git pull` + `uv run cbl-stems app`).

## Model registry
`models/registry.yaml` (built in) plus `data/models/registry.local.yaml` (your own models; same id overrides):
```yaml
default: bs-roformer-sw
models:
  - id: bs-roformer-sw
    name: "BS-RoFormer SW (6 stems)"
    architecture: bs_roformer          # an MSST model_type
    stems: [bass, drums, other, vocals, guitar, piano]   # display only; the real list comes from the .yaml
    checkpoint: { file: BS-Rofo-SW-Fixed.ckpt, urls: [primary, mirror], sha256: "" }   # sha256_prefix: for Meta's files
    config:     { file: BS-Rofo-SW-Fixed.yaml, urls: [...], sha256: "" }
    license: "..."
    trusted_pickle: false              # true only for official files that can't load in safe mode
```
- Model files live in `data/models/<id>/` (the `data/` folder is ignored by git).
- **If sha256 is blank,** the hash is recorded on first download (`checksums.json`) and checked every time after that.
- **Weights load in PyTorch's safe mode** (`weights_only=True`), so a checkpoint can't run hidden code. `trusted_pickle` is the explicit opt-out.
- **Model manager screen (M5, built):** list the models, download (with sha256 check, resume, mirrors), check files, add a model (drop `.ckpt` + `.yaml` or paste links; the type is guessed and the model test-loaded), set the default, and delete. Any model type vendor/msst can build can be added with no code change; the list of types is read from vendor/msst, so `git -C vendor/msst pull` brings new ones.
- Downloads and "add model" jobs run on their own thread; a separation whose model isn't downloaded queues the download and waits for it.
- Each separation job writes `run.json` (model, device, versions, timings, residual check), so results can be compared later.
- **Keep a local backup copy of every checkpoint you use.** The original upload of BS-RoFormer SW has already moved once when the author's account was deleted.

## Song project format (one folder per song)
```
data/library/<song-slug>/
  source.<ext>              original file, untouched
  stems/<model-id>/<stem>.flac   24-bit FLAC; runs from several models can sit side by side
  stems/<model-id>/run.json      model, device, timings, gain_db, residual_db
  stems/<model-id>/parts/<group>/<part>.flac, split.json   guitar / keys split further   (M9)
  stems/<model-id>/parts/heard/  the split models' estimates (kept, so other choices are quick)
  analysis.json             beats, downbeats, beat numbers, BPM summary, key (+ confidence), chords, metres   (M2)
  lyrics.json               words with times (Whisper), pasted lyrics                     (M3)
  cifra.json                chord chart: sections, lines, words with chords, interludes   (M3)
  notes/<stem>.json         note events: start, end, pitch, velocity/confidence          (M4)
  notes/<stem>.mid          optional MIDI export                                         (M4)
  project.json              mixer settings, loops/markers, chosen model run, UI state     (M1)
```
`gain_db` in run.json: if any stem would clip in a 24-bit file, all stems are turned down by the same amount and the player turns them back up, so the stems still add up to the mix.

## Screens

### Library
Lists the songs, with drag-and-drop or a file picker to import (WAV, FLAC, MP3, M4A, and the audio track of video files via ffmpeg). Each song shows its status: queued, separating %, analysing, ready.

### Separate (job dialog)
Pick the model, then which stems to keep. Shows progress, the estimated time left, and which device is being used. The job can be cancelled. **Analysis runs automatically after separation.**

### Song view (main screen)
1. **Transport:** play/stop, position, playback speed (50–100%, maybe up to 120%), A–B loop that snaps to the beat or bar, and a metronome click on the beat grid (optional).
2. **Info strip:** BPM (summary, plus a note if the tempo drifts), key (with an "alternative" e.g. relative minor when confidence is low), time signature guess.
3. **Stem lanes:** one per stem, each with a waveform, volume, pan, mute, solo, and a colour.
4. **Piano roll panel:** pick one stem (or overlay two, e.g. bass + piano). Notes scroll with the playhead. It has a keyboard down the left side and bar/beat lines from the beat grid. You can zoom both horizontally and vertically, and highlight the notes in the detected key's scale. Clicking a note shows its name (e.g. "F#3").
5. **Export:** selected stems (WAV/FLAC), the current mix (e.g. "everything but guitar"), MIDI per stem, and a time range.

### Models (built in M5)
Download, check, delete and add models, choose the default model, and the device for new separations (a small Settings box at the top). In the packaged app the songs folder can be changed there too (applies after Restart now); from Terminal it's a start-up setting (`CBL_STEMS_HOME`).

### Welcome (packaged app, M6)
On first start: the songs folder, download a model (BS-RoFormer SW or HTDemucs 6), how it works. The library then has a Quit button.

## Engine requirements (the critical part)
- Split long songs into overlapping chunks with crossfades (done: `separate.demix`). The accumulators live on the CPU, so the GPU only holds one batch. Mixed precision (float16) is used on NVIDIA only; Apple GPU and CPU run in float32. On out-of-memory, it retries with batch 1, then halves the chunk (minimum 3 s).
- One job at a time, in a background worker, so the UI never freezes. Progress is reported in % (`progress` callback; `should_cancel` to stop).
- Stems must add back up to roughly the original: `residual_db` in run.json measures this. If the "other" stem is not provided by a model, it can be computed as mix minus the sum of the stems (optional per model, not built yet).
- **Memory in the browser:** 6 stereo stems of a 5-minute song decoded as float32 take roughly 600 MB. That's fine on the M4 Pro, but measure it in M1. If it's a problem, stream decoded chunks through an AudioWorklet instead of holding full AudioBuffers.

## Milestones (finish and test each before moving on)
- **M0, engine spike (CLI only):** separate one song with BS-RoFormer SW on the Mac (MPS) and on CPU, and write FLAC stems. Record the timings in NOTES.md. Then repeat on Windows with CUDA. *Acceptance:* the stems sound right, and the CPU path completes.
- **M1, player:** library, import, separation job with progress, song view with stem lanes, mixer, transport, and stem/mix export. *(Built 14 Dec 2026; see NOTES.md for the Mac checklist.)*
- **M2, analysis + practice:** beat grid/downbeats, BPM, key, bar/beat ruler, snap-to-beat A–B loop, and speed change without pitch change. Chord detection (v1) was pulled in from "Future" at the owner's request. *(Built 14 Dec 2026; see NOTES.md.)*
- **M3, key change + cifra** (added by the owner, 14 Dec 2026): transpose in the player and in exports; lyrics from the vocals stem (Whisper) or pasted, chords placed above the words, editable, capo, PDF + text. *(Built 14 Dec 2026; see NOTES.md.)*
- **M4, piano roll:** per-stem transcription, the scrolling piano roll synced to playback, scale highlighting, and MIDI export. *(Built 14 Dec 2026; see NOTES.md.)*
- **M5, model manager:** registry UI, download/verify/add/delete, per-job model choice, keeping runs from several models for A/B comparison, and HTDemucs support (needs the `demucs` package). *(Built 14 Dec 2026; see NOTES.md.)*
- **M6, packaging for the team:** a one-click Mac app and Windows installer (the engine runs in the background and the UI opens in the browser), plus first-run model download. *(Built 14 Dec 2026: a small app that installs Python + packages with the bundled uv on first start; see NOTES.md.)* Since then (0.7-0.8.3, see NOTES.md): app window, library search/rename/key column, four chord finders, key options (Keep tone, Drums keep pitch, High quality), piano-roll chord inspector.
- **M7, better note engines** (owner, 20 Dec 2026; do this first: the score can only be as clean as the notes): *(Built 20 Dec 2026 as 0.9.0: Transkun for piano and MuScriptor small/medium for any stem next to Basic Pitch, chosen per stem per song, with A/B, compare overlay and Hear notes on the piano roll. Trial on O Come All Ye Faithful: Transkun clearly best on piano, Basic Pitch on bass; guitar/vocals by ear. Defaults stay Basic Pitch until the owner picks. ByteDance, aria-amt and YourMT3+ not added: not needed so far. See NOTES.md.)*
  - *0.9.4: MuScriptor medium is the default for piano, guitar, bass and vocals (owner's choice); Basic Pitch for other and as the fallback.*
  - Before M7 every stem was transcribed with Basic Pitch (small, works on any instrument, not great at any). Guitar notes are especially scattered.
  - No piano-specific SEPARATION model: on MVSEP's piano leaderboard BS-RoFormer SW (7.83 SDR) already beats their dedicated piano models (MDX23C / MelRoformer / SCNet, up to 6.19). Note recognition is where the gain is.
  - Selectable note engines per stem, like the chord finders: several kept side by side, chosen per song, compared on the piano roll. Candidates: piano: Transkun (Yujia Yan; state of the art on MAESTRO), aria-amt (EleutherAI; seq-to-seq), ByteDance high-resolution piano transcription; guitar / bass / vocals / other: MuScriptor (Kyutai + Mirelo, July 2026, open-weight multi-instrument, ISMIR 2026) and YourMT3+.
  - Check each before adopting it: weights licence (church use, non-commercial), no torchaudio / old TensorFlow (copy in inference code only, as with Beat This!/Basic Pitch), speed on MPS / CUDA / CPU, file size. Basic Pitch stays the default fallback.
  - Caveat: the piano models are mostly trained on solo grand piano (MAESTRO); on separated stems with bleed, and on stage/electric pianos, they may invent notes. Judge them on the owner's songs, not benchmarks, with a quick way to A/B engines on the piano roll for the same stem.
- **M8, score view (sheet music)** (owner, 20 Dec 2026; asked for by a worship-team pianist, like songscription.ai): *(Built 21 Dec 2026: 0.10.0 vocals lead sheet + bass, 0.10.1 piano grand staff, guitar slashes, optional 5-string bass tab; alphaTab; see NOTES.md. Owner: bass = bass-clef notation, tab optional, 5-string; vocals treble clef. Later: more layout options.)*
  - New "Score" panel: choose the source stem (bass, vocals, piano, guitar, other); chord symbols above the staff from the current chord finder; follows key change and capo; cursor synced to playback.
  - Notes -> notation on our beat grid (not a fixed BPM, so drifting live tempo works): straight 16ths vs triplets per beat, ties across barlines, rests, accidentals spelled for the key (music.py), the detected time signature (lots of 3/4 and 6/8).
  - A "simplify" setting: coarser rhythm, drop very short or quiet notes.
  - Piano: grand staff (treble/bass split by pitch, sensible heuristic). Vocals: lead sheet (melody + lyrics from lyrics.json/cifra + chords; smooth slides and vibrato). Bass: notation plus optional tab (fret choice that keeps hand movement small). Guitar: chords with rhythm slashes, not notes, unless the M7 engines prove clean enough.
  - Rendering in the browser: compare OpenSheetMusicDisplay, Verovio and alphaTab (alphaTab strongest for notation + tab together); check licences, pick one.
  - Export: PDF and MusicXML (to fix details in MuseScore, free).
  - Order: bass + vocal lead sheet first, then piano once M7's engines are chosen, then bass tab.
- **Self-updates** (owner, 20 Dec 2026, after M7; done before M8): *(Built 20 Dec 2026 as 0.9.1; see NOTES.md.)* The app checks the public releases repo `communitybalondon/cbl-stems-releases` (owner's choice over a church web page) for a signed `latest.json`, shows what's new and an Update button in the Library, downloads the code package (~4 MB), and the launcher installs it on Restart; if it fails, back to the previous version. Releases: `packaging/release.py` on the owner's Mac (gh). Updates replace the app's code, not the launcher: a launcher change means raising `LAUNCHER_API` (launcher.py) and `MIN_LAUNCHER` (release.py) together, and the apps then offer the new installer instead.

- **M9, split further** (owner, 25 Dec 2026): *(Built 25 Dec 2026 as 0.11.0: guitar from its stem, keys guided by the whole song, near-empty parts go into Rest; see NOTES.md.)* guitar -> electric + acoustic; keys (piano + other) -> piano, digital piano, organ, synth, rest (pads). "Split further" works on stems already separated; the parts add up to the stem. Models: MVSep Mega 53 stems (ZFTurbo, MSST v1.0.21), one ~78 MB BS-RoFormer per instrument (noblebarkrr on HF); no licence stated: private use, link, don't redistribute.
- **M10, more note engines** (owner, 25 Dec 2026; after M9): *(Built 25 Dec 2026 as 0.11.1: all three; defaults unchanged; see NOTES.md.)* MuScriptor Large (gated separately on HF, about 5.6 GB), ByteDance piano (MIT code, weights CC BY 4.0, 172 MB, Zenodo 4034264), aria-amt if its weights' licence allows (code Apache 2.0). YourMT3+: skipped (owner agreed: much weaker in MuScriptor's own tests, GPL, heavy dependencies).
- **M11, new interface** (owner, 25 Dec 2026; after M10, as 0.12.0): *(Built 25 Dec 2026; see NOTES.md.)* **look B, Timeline, chosen by the owner**, in light and dark (dark uses option A's colours). Mockups: Design canvas "CBL Stems makeover options", page "Timeline, light and dark". One fixed screen, transport always visible, nothing jumping while loading (measured: panels push each other on song load and when the score opens), not generic "AI-looking". The owner's list:
  - Light/dark is a sun/moon icon without a box, left of Separate again.
  - Four tabs: Stems, Piano roll, Scores, Chords (cifra). Library, Separate again, Models, Export and Quit always in the header.
  - Tracks: level, pan, mute, solo, plus piano-roll and score icons that open that tab with that stem selected (none for drums).
  - Split further lives on the track itself (Split / Join, as built in 0.11.0); the parts are indented sub-tracks. Piano and Other split together into one Keys group.
  - Zoom across and zoom up/down (buttons and slider) on both Stems and Piano roll; grid over the stems: Off, Bars, Beats.
  - Practice panel: speed buttons snap to 90, 75, 50, 25 % (and back up); the word and number change colour when speed or key is not the original; the key shows the original in brackets; a gear holds Keep tone, Drums keep their pitch, High quality; one-click resets.

- **M12, web version** (owner, 25 Dec 2026): *(Built 25 Dec 2026 as 0.13.0; see NOTES.md.)* Export > Advanced > Export for web. Ideas for later: setlists per Saturday, uploading straight from the app, saving songs for use offline.

### Future (not planned yet)
- **Better chords:** *0.8.x: four finders chosen per song (Original, Original + notes = default for new songs since 0.13.1, Jiang, BTC); analysis.json keeps them all under `chord_sets`. The owner found Original best on his Mac songs, Jiang best on Life is a Highway, and Jiang and BTC both better than Original on Come and Let Us Adore Him (25 Dec 2026); on 26 Dec 2026 he chose Original + notes as the default. 0.8.3 added the piano-roll chord inspector.* Next: chord corrections in the app (they double as test answers).
- **Key change quality:** 0.8.2 added an optional Rubber Band R3 render per key (off by default) and drums that keep their pitch; owner to judge.
- **Chained models:** split drums into kick/snare/toms/cymbals, and vocals into lead and backing.
- **In-browser "team edition"** (the owner asked about this during M6; first step would be timing BS-RoFormer SW converted to ONNX in Chrome on his Mac): a page hosted on the church site that runs ONNX-converted models with WebGPU, so there is nothing to install. The trade-off is that each new model needs converting before it works.

## Working agreements
- Plan before coding each milestone and confirm the plan with the owner.
- Keep a short `NOTES.md` of what's done and what's next, so a new session can pick up.
- Commit to git after each working step with clear messages.
- Never commit model checkpoints or audio files (`.gitignore` covers them).
- Run `uv run pytest` before committing.
- Each release: bump the version (pyproject.toml, ui/package.json, `__init__.py`, uv.lock's cbl-stems entry), add its section to `packaging/release-notes.md`, build, and the owner publishes with `packaging/release.py`. Never commit or copy the release key's secret half.
