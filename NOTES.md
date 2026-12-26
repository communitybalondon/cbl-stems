# NOTES

## Where we are: M6 (packaging) done and tested on Mac and Windows (RTX 2080)

The owner asked (during M6) why not a browser-only web app: answered (models must be converted to ONNX/WebGPU one by one, which breaks "add any model"; memory/speed unknowns; beats/chords/Whisper/PDF/time-stretch would all need rewriting). Kept as "Future: in-browser team edition", starting with a timing test of BS-RoFormer SW in Chrome if wanted.

### M6 done (14 Dec 2026)
Owner's choices: private repo, he shares the files himself (no in-app updates then; added in 0.9.1); unsigned (one-time "Open Anyway" / "Run anyway"); songs in Documents/CBL Stems; some team PCs are Windows without NVIDIA.
- **Approach: a small app that sets itself up** (~24 MB Mac zip, ~18 MB Windows installer) rather than a frozen 2–4 GB bundle: it holds `uv` (0.11.32, checksum-checked from its GitHub release), the code and `packaging/launcher.py`.
- **Launcher** (stdlib only, run by the bundled uv with uv's own Python 3.13): single instance (opens the browser if already running); first start or new build: copies the code to `<support>/app`, `uv sync --frozen --no-dev` into `<support>/env`, progress page in the browser (steps, uv's last lines, time so far, Try again on failure); starts the engine with `CBL_STEMS_HOME` (songs), `CBL_STEMS_MODELS`, `CBL_STEMS_SETTINGS`, `CBL_STEMS_PACKAGED=1`; restarts it on exit code 3; if it crashes, a page with the end of the log and Try again. `<support>` = `~/Library/Application Support/CBL Stems` / `%LOCALAPPDATA%\CBL Stems`.
- **Windows without NVIDIA:** `uv sync --no-install-package torch`, then PyPI's CPU build of the same torch version as the lock (~200 MB instead of 2.5 GB). Detected with nvidia-smi; part of the setup stamp.
- **Mac app:** `CBL Stems.app` with a bash start script, `LSUIElement` (no Dock icon: a script can't answer the Dock's Quit), clears the quarantine mark from its own files after the first approved open, notification while setting up. **Windows:** NSIS per-user installer (no admin) into `%LOCALAPPDATA%\Programs\CBL Stems`, Start menu + desktop shortcuts to a tiny NSIS `CBL Stems.exe` that starts uv with no console window; uninstaller asks whether to delete the setup + models; songs never deleted. Helper processes (lyrics, ffmpeg) start with `CREATE_NO_WINDOW`.
- **In the app:** Welcome page on first start (songs folder, download BS-RoFormer SW or HTDemucs 6, how it works); **Quit** button in the library; songs folder on the Models screen (applies after **Restart now**: `/api/quit {restart: true}` → exit code 3); "updated while running" banner offers Restart now.
- **ffmpeg:** `imageio-ffmpeg` dependency gives an ffmpeg binary, so MP3/M4A/video import needs nothing installed (`paths.ffmpeg()`).
- **Build:** `packaging/build.py` (Mac zip + Windows installer into `dist/`; checks uv.lock matches pyproject.toml). Icon: `packaging/assets/icon-source.png` → `packaging/make_icon.py` makes the rest.
- **Tested in Claude's Linux workspace** (the launcher is the same Python on every platform): fresh setup from the real uv.lock in about 2 minutes (3 GB of PyTorch here); an update (new build) re-syncs in under a second; Welcome page → change songs folder → restart (7 s) → Start → Quit (engine and launcher stop, page says so); engine killed → problem page → Try again brings it back. **Not testable here:** the Mac app itself (Gatekeeper, the start script) and anything on Windows (installer, shortcuts, CUDA vs CPU choice): those are the owner's tests.
- **Owner's additions (after M6 was built, before the first build):** library search over titles and lyrics (cifra incl. edits, pasted lyrics, Whisper; accent- and case-insensitive; every word must match; the matching line is shown), rename (✎; the folder keeps its name, the cifra's PDF title follows), Key/BPM columns show the key and speed last played (`C major → D major`, `145 → 123`), and ↺ Original / ↺ Reset buttons for key and speed in the song view (they appear only when changed).
- **uv.lock needs the owner's run** (new dependency imageio-ffmpeg; Claude's workspace can't lock: the PyTorch index is blocked). Build after that lock is pushed.

### M6 Mac test (14 Dec 2026): works
The 0.6.0 Mac app opened with no warning (the zip came through his folder, not a browser download, so it wasn't quarantined: team members will still see "Open Anyway" once). Model download from the Welcome page worked; separated a song, chords, tempo and key change all fine.

### Chords and guitar notes: test cases for "better chords" (owner, 14 Dec 2026)
- **Life is a Highway:** the main guitar riff is Dm C Bb, but the chord strip showed Bb for the whole section. Likely causes to check: chords changing faster than the beat-level smoothing allows (Viterbi change cost), the bass sitting on one note under the riff, and short guitar stabs. Good test song: compare against the known riff.
- Guitar notes on the piano roll are "very messy, scattered" (Basic Pitch on a distorted/strummed guitar stem). Bass and vocals are good.
- Owner: "fine for now, we can improve it later".
- **Experiment (15 Dec 2026, not released; git branch `experiment/chords-notes`):** piano/bass notes as evidence, an added-9th allowance in major/minor shapes (worship keys play B add9 = B C# F#, which also spells F#sus4), stronger bass when its notes are known. On Falai v1 and v2 then mostly agreed; with no correct chords to compare against it couldn't be judged. Next time: get the right chords for ~1 minute of a song (the owner marks them; a bar table was given in the chat) and score v1, v2 and a trained model (BTC) against them. Falai 2:37-3:07 is a unison riff (bass, keys and guitar together): no chord there is right.

### 0.13.1 (26 Dec 2026): notes only when asked for
The owner imported a song and was confused: only some tracks had notes. They were the piano and bass notes that "Original + notes" needs.
- **Those notes are now kept apart** in `notes/for-chords/` (`notes.FOR_CHORDS`), never shown; if the same notes are asked for later they're copied over at once. Songs analysed before 0.13.1 keep the notes they show.
- **Find notes** dialog (`FindNotesDialog.tsx`) from the Piano roll and Scores tabs: a tick box per pitched track (split parts too), the ones without notes ticked, each with its preferred engine. It replaces "Find the X notes", "Find all missing", "Find again" and "Find with MuScriptor".
- **Separate dialog:** "Find the notes too, for every track" (off): `find_notes` on the job, carried by the analysis, then a "notes" job.
- **Default chord finder: Original + notes** (`chord_engines.DEFAULT_ENGINE`), for newly analysed songs; a song keeps the finder it has, now also when it's analysed again (before, that went back to the default).
- **Checked** in Chrome and with a full analysis of a song (beats stood in, the beat model can't be downloaded here): chords v1notes, no notes shown, Find notes for bass + piano fills just those. **Not checked:** with MuScriptor's real weights (Basic Pitch stood in here).

### 0.13.0 (25 Dec 2026): M12, the web version
Owner's brief: mostly laptops, church hosting, no login, only he uploads packages from the app, 128 kbps MP3, under "Advanced" in the Export dialog.
- **Package** (`web_export.py`, job kind "web"): `<songs folder>/web/` is the whole website; `songs/<name>/` per song (plain-letter names, as accents break on FTP). MP3s through libsndfile (LAME, CBR 128; nothing extra to install). Scores for 3 rhythms x 13 keys, MIDI in 13 keys and chord charts for 13 keys x 8 capos are made at export and gzipped inside JSON (0.1-0.3 MB a stem), so the site needs no server code. Written to a hidden folder first, then swapped in.
- **Song list:** `songs.php` reads the folder; without PHP the page falls back to `songs/songs.json`, written at every export.
- **Player:** the same UI code built with `--mode web`; `web.ts` stands in for the engine. Levels, loop, speed and key are kept per browser; a new export of a song resets them. Left out: separate, split/join, chord finder and note engine menus, chord editing, high-quality key.
- **MP3 timing:** browsers remove LAME's padding; `Player.withoutPadding` handles one that doesn't. Checked in Chrome: 0 samples off the original stems, same length.
- **Checked:** PHP's own server and a plain static one, in a subfolder; no requests to other sites; all tabs, key and speed, search, MIDI, MusicXML, print. 6:09 with 5 stems: 29 MB, exported in 97 s here (2 CPU cores).
- **Not checked:** Safari, Firefox, a slow laptop (memory: about 640 MB for 6 stems of 5 minutes, twice that once speed or key changes), the church's hosting.
- **https is needed** for speed and key changes (AudioWorklet); the page says so on http.
- Told the owner: with no login the audio is open to anyone with the address; suggested the hosting's folder password, and asking CCLI UK about separated stems. `noindex` is set in the page.

### 0.12.1 (25 Dec 2026): the owner's first requests on the new interface
- Dark theme: a deep shade of the stem's colour behind the waves (`DARK_BLOCK`, Waveform.tsx). Grid lines half as strong in both themes. Gold line (4 px) under the chord row, over the time area.
- Piano roll: **Zoom window** (draw a box; Esc cancels; Fit goes back). Rows can now be up to 48 px high. If the playhead is outside the box, following it pauses until the next click.
- Clicking **Bars** hides the numbers on both tabs and is remembered. The row stays as a thin strip, so a loop can still be dragged there and the label still brings the numbers back.
- Models > Note engines: he put MuScriptor large in the models folder by hand, as the page seemed to say; the text now says to add it with the button. Tested here: a dummy file of the same size (5.5 GB) goes through the button and is refused by its checksum in 45 s.

### 0.12.0 (25 Dec 2026): M11, the new interface
Owner chose look B (Timeline) in light and dark from mockups (Design canvas "CBL Stems makeover options"); his list is in CLAUDE.md under M11.
- **Layout:** `.song` is a fixed column: header, the open tab + Practice panel, transport. Only the inside of a tab scrolls. Jobs and errors are cards over the page (`Notices`), so nothing is pushed. A song's length comes from run.json, so bars and chords are drawn before the audio is in. Layout shift while loading, measured in Chrome: 0.004 (0.1 counts as good).
- **Tabs** stay mounted once opened: `visibility: hidden` (so sizes are kept) and memoised, so a hidden tab costs nothing per frame. 60 frames a second on all four with 8 tracks playing.
- **Ruler and chord row** sit inside the scrolling timeline (`position: sticky`), so they always line up with the tracks, scroll bar or not.
- **Chords tab:** CSS columns as tall as the screen, read left to right; it turns to the column being sung; the mouse wheel turns them too.
- **Changed on the way:** tracks are shown vocals, guitar, keys, bass, drums (runs keep their model's order); speed goes down to 25 %; stem colours differ per theme; the note engine is one "Notes from" menu for the stem shown; grid lines thin out to every 2nd, 4th... bar when zoomed out; keys 1 to 4 open the tabs; a menu gives the keyboard back after a choice, so Space plays.
- **Kept, in new places:** time signature (transport), separation menu and A/B, Reset mixer (Stems toolbar), re-analyse, separation details and keyboard list (bottom of the Practice panel), "or" key and tempo drift (same place).
- **Checked in Chrome** with a real song: play across tabs, loop drag, speed steps, key, splitting while open, A/B while playing, songs with no analysis or no stems, both themes, 1440 x 900 and 1100 x 680. **Not checked here:** the app's own window on the Mac and on Windows, and by ear at 25 % speed.
- Owner on chords, 25 Dec: on Come and Let Us Adore Him, Jiang and BTC beat Original. Default stays Original.

### 0.11.1 (25 Dec 2026): M10, more note engines
Owner: 0.11.0's guitar and keys splits both work well.
- **MuScriptor large:** pinned revision and SHA-256 from Hugging Face's public file list. `_load_lean` (our addition to transcription_model.py) puts each weight straight onto the device in half precision (about 2.8 GB) instead of holding the model twice in full (about 11 GB). Small and medium load as before. hf_hub_download gives no progress, so `_watch_download` reads the size of its unfinished file.
- **ByteDance** (note_models/bytedance, 0.0.6, MIT; weights CC BY 4.0, Zenodo, checked by the MD5 published there): note model only, no pedal. Compared with the original package using real weights in the same format (PTify v3, github.com/ImSe4n/PTify, CC BY-NC-SA, used only for testing): outputs identical, 193 of 193 notes identical. On 90 s of O Come All Ye Faithful's piano those weights agree with 304 of Transkun's 327 notes, median offset 1 ms. The original's BatchNorm "momentum" lands in eps: kept, the weights were trained that way.
- **Aria-AMT** (note_models/aria_amt, rewritten: the original is CUDA only and needs torchaudio; code Apache 2.0, weights CC BY-NC-SA 4.0). Compared with the original code: vocabulary identical, 1,500 random pieces with no difference in notes, prompts or silence handling, 399 of 399 tokens the same with random weights, scores within 3e-5. Note lengths include the pedal.
- **Not checked here:** the real ByteDance, Aria-AMT and MuScriptor large weights (their sites are blocked in Claude's workspace), and all three on MPS/CUDA. ByteDance and Aria-AMT fall back to the CPU if the GPU can't run something.
- Idea: PTify v3 beats ByteDance on real upright/other pianos by its author's tests (MAPS), same format and size: could be added in a few lines if ByteDance looks useful.

### 0.11.0 (25 Dec 2026): M9, split further
- **split.py:** groups "guitar" (from the guitar stem) and "keys" (piano + other, the models listen to the whole song). Each instrument's model runs once per separation; its estimate is kept (16-bit FLAC in `parts/heard/`), so ticking other instruments takes seconds. The ratio mask (STFT 4096/1024) is done in ~24 s blocks with a margin (same result as in one go, tested), so memory stays low. The stems are taken at full level first (`gain_db` undone), or "rest" would come out wrong. Models are checked against the SHA-256s of the owner's trial downloads.
- **Nearly empty parts** go into Rest: heard (within 15 dB of the keys) under 10 % of the playing time and never the loudest for 8 s. On the trial song: synth and electric piano fold, piano, organ and rest stay. The guitars never fold.
- **A run's `stems` don't change** (analysis, chords and the cifra must not count anything twice): `run_info` has `splits` and `heard`; `library.playing_tracks(run, mixer)` = what plays; `mixer.split` = groups shown split; `PART_GROUP` / `PART_KIND` = a part's group and the stem it's treated as for notes and scores. Same rules in `ui/src/tracks.ts`: change both. A group's fader, pan, mute and solo work on top of its parts' (second panner in the player, second pass in export.py).
- Separating a song again drops its parts; splitting again drops the old parts' notes and high-quality key renders.
- **Checked:** 157 tests; the page in Chrome with a real song and stand-in models (split while playing carries on at the same spot, join and split again under 2 s, key change, export list, piano roll); the real architecture and config with random weights. **Not checked here:** the real weights inside the app (the trial ran them on the owner's Mac), Windows/CUDA (20 s pieces on 8 GB; they halve if memory runs out).
- tools/split_trial.py removed (split.py replaces it).

### M9 trial result (25 Dec 2026)
"From the Inside Out (Live)", 6:19, on the owner's Mac (MPS); 38.8 min for all 12 model runs, about 3 min each (the six-stem separation itself: 2.8 min).
- **Owner, by ear:** guitars A and B nearly the same, A slightly fewer artefacts. Keys B better: A split the organ into organ + synth, and he heard only organ.
- **Measured:** A minus B leaves -17.6 dB (electric) and -8.1 dB (acoustic). Synth is -9.6 dB of the keys in A, -24.7 in B; organ -5.5 in A, -2.6 in B. In B, share of the time a part is within 15 dB of the whole keys: organ 86 %, rest 76 %, piano 37 %, digital piano 8 %, synth 2 %. Parts add up within -91 dB or better.
- **So for 0.11.0 (owner agreed; "Rest" is the name, one Keys group is fine):** guitars from the guitar stem, keys (piano + other together) guided by the whole song, near-empty parts folded into the rest.

### 0.10.1 (21 Dec 2026): M8 step 2 (piano, guitar, bass tab) + sections that fold up
Owner after 0.10.0: sheet music reads OK; more layout options later ("bars per line etc."); asked for Piano roll, Cifra and Stems to fold up like Score; existing songs still showed Basic Pitch (notes are only found again on request).
- **score.py:** events now carry chords `(start, end, pitches)`; `Staff` (clef, written shift, lyrics, slash, tab) and `build(staves, ...)` writes one or two staves (`<staves>2</staves>`, `<backup>`, voice 1/staff 1 and voice 5/staff 2, `<staff>` after the notehead as MusicXML orders it). `snap_notes` (grid + lag correction + triplets) is shared; `one_line` = one note/chord at a time with gap closing. **Piano** (`piano_hands`): notes starting together are a chord; C4 and up -> right hand, below F#3 -> left, in between -> the hand that's been playing nearest; chords capped at 6/4/3 notes per hand (outer notes + loudest). **Guitar** (`guitar_slashes`): Detailed = a slash per strum (notes starting together), Simple/Very simple = a slash per beat the guitar plays on; on B4, or Bb4 in keys with 2+ flats (no natural sign). **Bass tab** (`bass_tab`): 5-string B0 E1 A1 D2 G2, frets 0-20, Viterbi keeping hand movement small (fret jumps, string changes, low positions preferred, open strings neutral); written as `<staff-details>` tuning + `<technical><string>/<fret>` (MusicXML string 1 = G). alphaTab: the panel sets each staff's showStandardNotation/showTablature after loading (its own default for a tuned staff is tab only).
- **Bug fixed:** `<transpose>` had chromatic -12 *and* octave-change -1, which add up (two octaves); now `octave-change -1` only (alphaTab showed it; MuseScore would have played bass 2 octaves low).
- **UI:** `panels.ts` (`usePanel`: open/closed per section in localStorage): ▸/▾ titles for Stems (lanes hidden, transport still plays), Piano roll (Hear notes stops while folded; a lane's 🎹 opens it), Score (closed by default), Cifra. Score: Piano / Guitar (chords) buttons, Tab checkbox for bass, Bars per line (alphaTab `display.barsPerRow`). Piano roll: "Find with MuScriptor (stems)" when a stem's notes predate its default engine and that engine is ready on this computer (`defaults` from `/api/.../notes`).
- Checked on the owner's songs (Basic Pitch notes; Transkun piano on the test copy): grand staff, slashes and tab render; folding survives a reload. 145 tests.

### 0.10.0 (21 Dec 2026): M8 step 1, the score view (vocals lead sheet + bass)
Owner's answers: bass = standard notation on the bass clef (tab only as an optional extra later, 5-string B E A D G); vocal lead sheet on the treble clef; renderer alphaTab (1.9.0, MPL-2.0; OSMD 3.0 BSD and Verovio 6.5 LGPL also checked: alphaTab is the one with notation + tab together).
- **score.py:** notes (the stem's shown engine, `notes.read`) + the beat grid of the chosen metre -> MusicXML 4.0 (DIV = 12 per quarter). Times become fractional beats (BeatMap, padded 64 beats each side); the typical offset of note starts near a beat is taken off (note finder vs beat finder lag); a beat is a triplet only with clear evidence (a start within 0.05 beat of a third, and 2.5x better fit than 16ths; at Simple 2 such starts; Very simple never); Simple snaps to 8ths and drops < 0.18 beat, Very simple < 0.35 beat; one note at a time with gaps under 1/4, 1/2, 1 beat closed; Simple/Very simple fold notes 10+ semitones off their neighbours' median back by octaves, and bass above G3 down (overtones/bleed). Notation: split at barlines and beats; whole-beat values (half/dotted half/whole) only on strong beats and not across a chord change; ties across barlines; triplet brackets. Key signature from the key after the key change (sharps/flats; C/Am neutral spelling), chord names (`<harmony>`, with `<offset>` inside notes) from the current chord finder, lyrics from cifra.json syllable times (else Whisper words) split at vowel groups (English final silent e kept with its word) and matched to notes in order by DP. Bass written an octave up (bass clef + `<transpose>`); vocals written an octave up when the median is below middle C (treble clef, as in hymn books). Bars numbered like the app's ruler (bar 1 = first downbeat; a pickup bar is 0). 3/4, 6/8, 12/8 (dotted-quarter beats) and x/8 eighth beats.
- **Routes:** `GET /api/songs/{slug}/score/{stem}` (JSON: musicxml + first_beat, beat_ticks, beats for the cursor) and `.musicxml` (download); `simplify`, `transpose`, `metre`.
- **ScorePanel.tsx:** closed by default ("▸ Score"); alphaTab loaded on first open (dynamic import; ~1.3 MB chunk), page layout on white "paper", our own cursor (beat bounds from `api.boundsLookup`, song time -> beat -> tick, interpolated between beats; scrolls to the line being heard unless you scrolled in the last 4 s), click a note = seek, MusicXML link, Print / PDF (`api.print()`), size −/+; Bravura font in ui/public/alphatab/font (SIL OFL).
- Checked on the owner's O Come All Ye Faithful and Falai pelas montanhas (Basic Pitch notes; MuScriptor notes should be cleaner): renders with key, chords, ties, lyrics; cursor matches the transport; click seeks. 8 new tests (140 in all).
- Next (0.10.1/0.10.2): piano grand staff, guitar chord slashes, optional 5-string bass tab.

### 0.9.5 (21 Dec 2026): MuScriptor for the team (shared copy or a token)
Only MuScriptor (small/medium) is gated on Hugging Face; everything else downloads freely (BS-RoFormer from public HF pages, Whisper turbo, Transkun from PyPI, Jiang/BTC from GitHub). Owner's choice for team machines: a church copy. Decision: a Google Drive folder shared with named team members (not public, not a link built into the app, since the update packages are public), plus Models > Note engines: a short list of MuScriptor's conditions with an "I accept" box, then **Add from a file** (`POST /api/note-engines/file?accepted=true`: the size is told by SHA-256, `note_engines.MUSCRIPTOR_FILES` pins both sizes from the owner's downloads; installed to `<models>/notes/muscriptor-<size>/` with its config.json and a `checked` marker; `_muscriptor_cached` looks there before the HF cache) or **Sign in** with a pasted HF token (`POST /api/hf-token`: whoami, `login(skip_if_logged_in=False)`, then `auth_check` per size). Tested here with the real small file through the running app (uploaded, then 38 bass notes found offline).

### 0.9.4 (21 Dec 2026): MuScriptor medium by default
Owner, after listening: MuScriptor medium works well for piano, guitar, bass and vocals, so it's the default (`note_engines.STEM_DEFAULTS`; "other" stays Basic Pitch). ByteDance, aria-amt and YourMT3+ not tried: maybe later. "Find notes" (no engine named) = `engine="auto"`: each stem's default; if it fails (e.g. gated weights on a machine without HF access), that engine isn't tried again in the job and those stems get Basic Pitch, with a line in the job log. An engine asked for by name still fails loudly. Shown engine per stem (`notes.shown_engine`): the song's choice, else the default, else Basic Pitch; `/api/.../notes` sends it as `chosen` (+ `defaults`). Existing songs show their Basic Pitch notes until MuScriptor's are found. Tests run with `STEM_DEFAULTS = {}` (conftest) so they never download.

### 0.9.3 (21 Dec 2026): controls next to what they change
The owner couldn't find the note-engine choice (a grey row inside the piano roll, below the lanes) and expected clicking a stem to open its notes. Now: a 🎹 button on each pitched stem lane (shows that stem in the piano roll and scrolls there; says "Find notes" if none yet); the piano roll's stem buttons each carry an engine menu ("Piano | Transkun ▾"), and Compare, ⇄ A/B, Hear notes, the note count, MIDI and Find again share the header row (wraps on narrow windows); an engine not run yet shows a row below with its Find button, about text and download size. The chord finder menu (+ "+ finders" for ones not run) moved from the BPM/Key strip to the left of both chord rows (it stays in the strip only for a song with no chord row). Menus are sized to the shown choice (`field-sizing: content`). UI only; the second release through the Update button.

### 0.9.2 (20 Dec 2026): the first real update
The test release for the Update button. Adds: after an update the Library shows once "Updated to <v>" with what's new (from `<support>/updates/<v>/ready.json`; OK sets `seen_version`), and the Library asks every second until the first check after the start is in (it used to wait up to a minute to show the banner). 0.9.1 was installed by hand on the owner's Mac and published (release live and signed correctly). Elias's MacBook still has 0.8.3: it needs 0.9.1 (or newer) installed by hand once.

### 0.9.1 (20 Dec 2026): the app updates itself
Owner's choices: a public releases-only repo (`communitybalondon/cbl-stems-releases`; the code repo stays private), published with `gh` from his Mac (gh 2.102 installed).
- **Release:** `packaging/build.py` now also makes `CBL-Stems-<v>-update.zip` (the app's code, ~4 MB: what the launcher copies into `<support>/app`) and `-notes.md` (from `packaging/release-notes.md`, required). `packaging/release.py` signs `latest.json` (version, notes, the zip's SHA-256 + size, installer links, `min_launcher`) with the Ed25519 release key and publishes all four files as release `v<v>` with `gh` (makes the public repo the first time; `--replace` to redo a version). `keygen` makes the key once: secret in `~/.config/cbl-stems/release-key` (0600, owner backs it up), public in `src/cbl_stems/update_key.txt`. build.py refuses to build without the public key.
- **App (updates.py):** checks `releases/latest/download/latest.json` 8 s after the start, then every 6 h (and when the version number in the Library is clicked); offers only a newer version whose signature is the release key's. Update downloads the zip, checks size + SHA-256, unpacks it (no unsafe paths; build.json must match) into `<support>/updates/<v>.tmp`, writes ready.json, renames to `<support>/updates/<v>`. Then "Restart now" (exit code 3). Only in the packaged app (`CBL_STEMS_UPDATES` + `CBL_STEMS_LAUNCHER_API` from the launcher, and a release key); a git checkout says "update with git pull". Ed25519 is plain Python (`ed25519.py`, RFC 8032 vectors + checked against the cryptography library): no new dependency.
- **Launcher:** at every start and restart it runs the newest of: what's installed (if complete: the stamp), its own bundled code, downloaded updates it can run (`min_launcher` <= `LAUNCHER_API` = 1). While installing, the setup page shows on the app's address and the app's page moves there and back by itself. If an update fails (e.g. uv sync), it writes `updates/failed.json`, goes back to the previous version (the previous update folder is kept for that) and the app shows "didn't install ... Try again". Older update folders are tidied after a successful install. Reinstalling an older installer by hand doesn't undo an update (a newer build of the same version from the installer does install).
- **Limits:** updates replace the code, not the launcher or the bundled uv: changing those needs `LAUNCHER_API`/`MIN_LAUNCHER` raised, and the apps then link to the new installer. 0.9.0 and older have no updater: everyone installs 0.9.1 by hand once.
- **Tested in Claude's workspace** with the real launcher (a stand-in uv that installs nothing, a local HTTPS release server with a test key): 0.9.1 → banner with what's new → Update → Restart now → setup page → back as 0.9.2; a 0.9.3 whose setup fails → back on 0.9.2 with the red "didn't install" banner. 23 new tests (127 in all).

### 0.9.0 (20 Dec 2026): note engines side by side (M7)
Built after the trial below, as planned (owner confirmed). Basic Pitch stays the default; the owner picks per stem by ear.
- **Engines** (`note_engines.py`): `basic_pitch`, `transkun` (piano only), `muscriptor-small`, `muscriptor-medium` (every pitched stem; told which instruments to expect: piano = acoustic/electric piano, bass = electric/acoustic bass, guitar = the three guitars, vocals = voice, other = free). Every engine's notes get the same per-stem clean-up as Basic Pitch's (one note at a time for bass and vocals, sung notes joined).
- **Storage:** Basic Pitch's notes stay in `notes/<stem>.json`; others in `notes/<engine>/<stem>.json`; `notes/choice.json` = which engine each stem shows. `notes.read(slug, stem)` gives the chosen engine's notes, falling back to Basic Pitch's, so MIDI export and the "Original + notes" chord finder follow the choice. API: `GET /api/songs/<slug>/notes` (+ `engines`, `chosen`, `catalogue`), `GET .../notes/<stem>?engine=`, `.mid?engine=`, `PUT .../notes/<stem>/engine`, jobs `{"kind": "notes", "engine": ...}`.
- **Transkun** copied in (`note_models/transkun`, MIT): ModelTransformer/LayersTransformer/Util/Data/CRF; changes: mel filters computed here (HTK, same as torchaudio's default; test against librosa's), pretty_midi imported only by the MIDI helpers, Evaluation (mir_eval) left out. Weights: the 2.0.1 wheel from PyPI (pinned URL + SHA-256), 2.0.pt taken out of it (SHA-256 checked) into `<models>/notes/transkun/`. Runs on the job's device, falls back to the CPU if the GPU can't. Through the app on O Come's piano stem: 1307 notes (as in the trial), 193 s on Claude's 2 CPU cores including the download.
- **MuScriptor** copied in (`note_models/muscriptor`, code MIT; package 0.4.0 depends on beat-this, which needs torchaudio): transcription_model, events, accelerator, models, modules, tokenizer, utils (sampling, resample, audio, download, midi, beats for helpers only; its tempo detection is never called). Weights via Hugging Face (pinned revisions small 8c127f6, medium f322369; gated: accept the licence, `uvx hf auth login` once): found in Hugging Face's cache when already downloaded (the owner's Mac), otherwise downloaded with the saved login; a clear message if the login is missing. Chunks that hit its 2000-token limit ("did not emit EOS") are dropped (5 s each), as those were nonsense on bass. Through the app (cache found, offline) on O Come's bass: 567 notes after the one-at-a-time clean-up (1168 raw), 269 s on 2 CPU cores (17 s on the M4 Pro in the trial).
- **Piano roll:** a bar under the stem buttons for the shown stem: engine menu ("not run yet" marked; picking one shows what it is, its download size and a button to run it, then shows it when done), **⇄ <previous engine>** A/B swap, **Compare** (a second engine drawn outlined underneath: where both agree the filled note covers it, so only differences show white), **♪ Hear notes** (the player plays the shown notes with a soft triangle+sine tone on the click's clock, so it follows speed, loops and seeks; own level, bypasses the master), note counts. Checked in Chrome: choice saved, counts 2737 -> 1307, compare, A/B, 60 oscillators in 3 s of hearing and none after turning it off, no errors.
- No new packages (einops ours; safetensors via demucs; huggingface_hub via faster-whisper/demucs), so no `uv lock`.
- Team: MuScriptor needs each machine's own Hugging Face login until a church-hosted copy exists (with the auto-update work, after M7).

### M7 trial (20 Dec 2026): note engines on O Come All Ye Faithful (no code in the app yet)
Owner confirmed the M7 plan. MuScriptor weights are gated on Hugging Face (per account): plan is that only the owner accepts and downloads; the team later gets a church-hosted copy (CC BY-NC allows non-commercial sharing with credit; the app shows the same terms first). Huggingface.co is blocked from Claude's workspace, so MuScriptor ran on the owner's Mac (uvx muscriptor 0.4.0, MPS, `--instruments` per stem); Transkun 2.0.1 ran in Claude's workspace (CPU, inference only: torchaudio's mel filters replaced, mir_eval/pretty_midi/ncls not needed; weights 56 MB in the PyPI wheel).
Measured on each stem (no ground truth): notes per minute, notes outside the key / outside the chord strip's chord, and how many note starts sit within 150 ms of an onset in the stem's audio (librosa) and how tightly:
- **Piano:** Basic Pitch 2737 notes, 66% near onsets, spread 51 ms. **Transkun 1307 notes, 93%, spread 8 ms**; MuScriptor small 1176 / medium 1367 notes, 87-88%, 12-15 ms. Transkun and MuScriptor medium agree on ~90% of each other's notes (two independent models), and ~92% of theirs are in Basic Pitch's too: Basic Pitch's extra ~1400 notes are very likely clutter. Transkun 161 s for the 6:09 stem on 2 CPU cores; MuScriptor small 14 s / medium 28 s on the M4 Pro.
- **Bass:** Basic Pitch (one note at a time) best: 538 notes, 49% near onsets. MuScriptor small 1168 notes, 25%, 18% of note time where the stem is quiet; **medium got stuck** (13 of 74 chunks hit the 2000-token limit: 5172 notes, 41% out of key). Keep Basic Pitch for bass.
- **Guitar:** MuScriptor much tighter timing (spread 20-22 ms vs 50) but 2-3x the notes (small 1275/min with 6% out of key; medium 1772/min, 0.2% out of key, 6% in quiet parts). Owner to judge by ear.
- **Vocals:** no clear winner by these measures (sung starts are soft): Basic Pitch 40% near onsets, MuScriptor 32%; medium 879 notes vs Basic Pitch 466. Owner to judge.
- **Other (pads):** MuScriptor small found nothing, medium 128 notes: keep Basic Pitch.
- MuScriptor's MIDI has a tempo map (its own Beat This! run) and no quantizing by default; we read it as seconds.
- Owner got 11 MIDI files (each stem from each engine, 120 BPM in seconds) to judge in Reaper.

### 0.8.3 (15 Dec 2026): piano roll keyboard and chord inspector
Owner (after 0.7.3): the piano roll design is confusing; black keys shouldn't reach the right end; clicking a chord should show which chord it is, highlight its notes and light them on the keyboard (for transcription).
- **Keyboard drawn like a piano:** white keys run the full width (92 px) and reach halfway into the neighbouring black keys' rows (E-F and B-C meet at a row edge), with a gap line under each; black keys are 60% wide on top, with a little shine. Lit keys show their note name when rows are 9 px or taller. The roll's B-C line (one per octave) is stronger, E-F faint.
- **Chord row above the roll** (the chord strip's chords, transposed as shown). Clicking a chord there, or anywhere on the roll, marks that chord's stretch (or the beat, without chords): its notes are outlined in gold, their keys lit gold, and the header says e.g. "Chord strip G · Notes G7 (G B D F)" (+ notes outside the shape, dimmed). Esc or ✕ closes. Clicking still moves the playhead and names a clicked note.
- **Naming from notes** (`music.ts chordFromNotes`): 20 shapes (triads, 5, 6, 7ths, sus2/4, 7sus4, add9/madd9, 9ths, dim/aug/dim7/m7b5); score = notes in the shape minus 0.8 x notes outside, small costs for missing notes (hardly for a missing 5th) and longer shapes, a bonus when the root is the bass. Tuned on Falai (40 chords, piano + bass notes): keep the 5 strongest note names at >= 30% of the strongest, bass bonus 0.3 from the bass stem (0.15 from the lowest note): same root as Original on 31/40 (keeping everything >= 12%: 24/40). The remaining differences are mostly open voicings (no 3rd: "C5") and sus/add9 shapes, which is what the piano plays.

### 0.8.2 (15 Dec 2026): high-quality key change (Rubber Band, off by default); steadier Keep tone
Owner: Keep tone fine at -1/-2, "fluctuates quite a lot and becomes unusable" from -3; asked for Elastique Pro or similar. Elastique is zplane's closed, paid library (Reaper licenses it): not possible. Rubber Band (GPL, pylibrb binding with abi3 wheels for Mac arm64, Windows, Linux) R3 "Finer" engine with formant preservation is the closest free match. Owner: off by default.
- **Measured** on a 20 s stretch of Falai's "other" stem, "wobble" = how much the output-vs-input tone (24 log bands, 46 ms frames) jumps frame to frame: -2/-4/-6 st: live Keep tone (auto formant base) 0.645/0.794/0.832; live with a fixed 120 Hz base 0.627/0.739/0.775; Rubber Band R3 + formant 0.564/0.715/0.756. So Rubber Band is steadiest; the fixed base helps the live path a little and is now used (`FORMANT_BASE_HZ`).
- **Speed:** R3 offline ~9x real time per stereo stem per core (R3 short window / R2 ~25-29x, not used); stems run in parallel (GIL released: 2 stems took half the time). Falai (4:34), 4 stems: 58 s on Claude's 2 cores; the M4 Pro should take ~10 s.
- **How it works:** ⚙ next to Key holds Keep tone, Drums keep pitch, High quality (`hq_pitch`, default off). With HQ on and a key change, the song view asks `POST /api/songs/<slug>/runs/<run>/pitched {semitones, formant, skip}`; if the render isn't there a `pitch` job renders it (`pitch_hq.render`: R3, formant preserved with Keep tone, the drums skipped with Drums keep pitch; 24-bit FLAC into `<song>/pitched/<run>/<tag>/`, newest 3 kept); a job for an older key is cancelled. When ready the player decodes the files and `useBaked()` swaps them in at the same spot: at 100% speed they play as plain buffers (no live processing at all), other speeds go through Signalsmith with no key change; any other key drops back to the live version at once. Tested in Chrome: switch while playing, no errors.
- **Exports** follow the player's options now (`export.retune_tracks`): drums keep pitch, and with HQ the key change is Rubber Band per stem (then Signalsmith for speed); before, exports pitched the drums too.
- **New dependency `pylibrb`: uv.lock must be updated on the Mac** (`uv lock`; Claude's workspace can't reach the PyTorch index). build.py refuses to package until it is.

### 0.8.1 (15 Dec 2026): "Original + notes" chord finder; Original is the default again
Owner tried 0.8.0: on Falai and O Come All Ye Faithful (Mac) the Original chords are better than both trained models; on Life is a Highway (Windows) Jiang is better. "Good to have options." Asked for an "Original + notes" option, then a high-quality key change (Rubber Band, an option, **off by default**), then the piano roll.
- **Original + notes** (engine `v1notes`) is the parked experiment (branch `experiment/chords-notes`) merged in: piano notes as evidence next to the sound (struck notes count 1.5x), the bass line's notes for the bass, room for an added 9th in major/minor shapes. Applied only in this mode: **Original (`v1`) is unchanged** (checked: identical 105 chords on Falai to the owner's own analysis.json). Piano/bass notes are found first if missing (Basic Pitch, ~18 s for Falai in Claude's workspace); without them the finder is left out.
- **Default finder is Original** again (`DEFAULT_ENGINE = "v1"`); a song keeps its choice when chords are found again. Menu order: Original, Original + notes, Jiang, BTC. The song view offers *Try the other chord finders* / *Add <finder>* whenever a finder is missing for a song (older songs, or one that failed).
- Keep tone: owner says fine at -1/-2, "fluctuates a lot" from -3 down. Next: Rubber Band R3 render (off by default) and a fixed formant base to try.

### 0.8.0 (15 Dec 2026): trained chord finders (Jiang, BTC), chosen per song
Owner agreed (after 0.7.4) to try two trained chord models instead of tuning v1 further.
- **Both are MIT, with published weights:** Jiang et al. 2019 "Large-Vocabulary Chord Transcription via Chord Structure Decomposition" (music-x-lab, commit 481f4ce, 5 networks x 5.7 MB; vocabulary "submission": maj/min/dim/aug, sus2/sus4/7sus4, 7/maj7/m7/dim7/m7b5, 9/maj9/m9/11/13, inversions /3 /5 /b3 /b7 /2) and BTC (Park et al. 2019, jayg996, commit 2682317, 12 MB large-vocabulary weights; 170 chords, no inversions). The lv-chordia PyPI package (Jiang, MIT) needs h5py/pydub/pretty_midi and pydub needs audioop-lts on Python 3.13, and uv.lock can't be updated from Claude's workspace (PyTorch index blocked), so **the inference code is copied in** (`src/cbl_stems/chord_models/`, licences alongside; BTC: np.float -> float only). Weights download on first use from raw.githubusercontent.com at those commits, checked against fixed SHA-256s, into `<models>/chords/`. BTC's checkpoint holds a numpy scalar: loaded with `weights_only=True` plus an allowlist for it.
- **Input:** the full mix, mono 22050 Hz (what both were trained on). Tried the mix without vocals and drums too: Jiang mix vs no-vox/drums agreed 78% (Falai) / 95% (O Come); no reason to prefer it.
- **On the beat grid:** Jiang's own HMM decoder (changes only on beats: beat 1 penalty 15, mid-bar 45, other beats 100, none between beats) fed with the song's beats and bars; BTC's per-frame scores through the same decoder at 0.35 x those penalties (tried 0.05-1.0: about as many chords as Jiang and the most agreement with it). Chord starts snap exactly to beat times (fixes "chords a bit early").
- **Comparison, no ground truth** (root + major/minor agreement over time): O Come All Ye Faithful (Passion, Eb): Jiang vs BTC 89-92%, v1 vs either 73-78%. Falai: Jiang vs BTC 70-79%, v1 vs either 55-62%. The trained models agree with each other much more than with v1. Both find C#m7 at 0:20 in Falai (v1: C#m then B), Jiang writes slash chords (Bb/D, Eb/G) as worship charts do. Judging which is right is the owner's: the song view offers all three.
- **Speed (Claude's workspace, 2 CPU cores):** Jiang 18-25 s, BTC 1-3 s per song; full analysis of a 3.5-minute song 49 s (was ~25 s), chords-only job 16 s.
- **In the app:** analysis runs v1 + both trained finders; analysis.json keeps `chord_sets` (all three), `chord_engine` (Jiang by default) and `chords` (the chosen set, used by the chord strip and cifra as before). **Chords** select next to Key picks the finder per song (`PUT /api/songs/<slug>/chords`); the cifra is rebuilt with the new chords unless it was edited by hand. Songs analysed before: *Try the new chord finders* runs a `chords` job (beats, key and stems kept; moves the song to Jiang). A finder that fails (e.g. no network for the first download) is left out with a log line instead of failing the analysis. Longer no-chord stretches show as *N.C.* in the chord strip.
- Owner to judge on his songs (Life is a Highway riff Dm C Bb; Falai) which finder to keep as default.

### 0.7.4 (15 Dec 2026): Keep tone, drums keep their pitch
Owner: on the Mac slowing down sounds clean (like Elastique Pro in Reaper), on Windows tuning down sounds muffled (like Reaper's default). Same stretcher and settings on both, so most likely slowing down (pitch kept) was compared with tuning down (everything moves down, including cymbal shimmer and formants). Owner to compare the same change on both machines. Added:
- **Keep tone** (on by default): Signalsmith's `formantCompensation` on key changes. Offline measurement in Chrome (a 150 Hz buzz with fixed resonances, brightness as spectral centroid): −5 st loses ~720 Hz of brightness without it, ~590 Hz with it; +5 st gains ~880 Hz without, ~565 Hz with. So it helps, partly. `formantBaseHz` hints (100–400 Hz) changed little: left on 0 (automatic).
- **Drums keep pitch** (on by default, shown when the run has a drums stem): the drums play through a second stretch node with the same timing and settings but no key change (speed still applies). Offline test: onsets of the two nodes agree within ~2 ms with a key change on one (the transient smear of pitch shifting), exactly when settings match; latency identical (120 ms). Drum bleed in the other stems still moves with the key.
- Both are app-wide settings (`keep_tone`, `drums_keep_pitch` in settings.json), switchable while playing, next to the Key buttons.
- Owner said the Dock icon isn't a big deal: parked.

### 0.7.3 (15 Dec 2026): owner's requests
- 0.7.2 confirmed on the Mac: the app window is no longer sluggish.
- **Quit** in the song view and on the Models screen too (top right; packaged app only); **‹ Library** is a button.
- **Copy** in the cifra copies with formatting (`/api/songs/<slug>/cifra.html`, `cifra.render_html`): fixed-width font with non-breaking spaces so the chords stay over their syllables in Word/Pages/Google Docs, chords bold orange, sections bold; plain text too (for WhatsApp etc.). Before, Word got plain text in its own proportional font, which broke the alignment.
- **New icon** from the owner (`packaging/assets/icon-source.png`); `packaging/make_icon.py` now makes the .icns/.ico and the window/taskbar icons (`ui/public/icon-*.png`) from it. The Mac Dock still shows the browser's icon while running (only a native window could change that); Windows' taskbar shows the app window's own icon.

### 0.7.2 (15 Dec 2026): app window sluggish on the Mac, no Dock icon, Quit didn't close it
Owner: 0.7.1's own window felt sluggish (the same app in a normal Chrome tab didn't), had no Dock icon, and stayed open after Quit. engine.log was clean apart from shutdown noise. Cause: the launcher started Chrome's binary directly, as a child of CBL Stems.app (which has no Dock icon, LSUIElement), so macOS treated it as a hidden helper: no Dock icon, lower priority. Fixed:
- On the Mac the window is opened through `open -n -a "<browser>.app" --args --app=... --user-data-dir=...` (like the Finder), so the browser runs as its own app: Dock icon (the browser's, not CBL Stems': our own icon would need a native window) and normal priority. Not testable in Claude's Linux workspace: owner to confirm.
- Quit closes the app window: when the engine stops normally, the launcher ends the browser processes using the window's own profile (`pkill -f user-data-dir=<support>/window`; PowerShell on Windows). A page can't always close its own window (Chrome refuses once you've moved between pages in it).
- The event stream ends as soon as the engine is stopping, so shutdown is quick and engine.log no longer gets the "timeout graceful shutdown exceeded" tracebacks.

### 0.7.1 (15 Dec 2026): start screen from the first second; one active window
Owner, first 0.7.0 start on the Mac: no start screen for a while, then a Chrome tab AND the app window, both usable. His launcher.log showed why: the window was opened at the launcher's setup page, which closed half a second later (the update's setup was quick) while the engine took over the same address; the engine took a long time to answer (first start after an update: macOS checks the new files), so the window showed Chrome's "can't connect" page, and 40 s later the "no window" safety net opened a tab. Fixed:
- The start screen (setup progress, or "CBL Stems is starting") is served by the launcher on **its own address** and stays up until the engine answers; then it moves itself to the app (`status.engine_url`). The app keeps its usual address (8765). `launcher.log` now says how long the engine took ("engine answering after N s").
- **One active window:** each page sends an id with `/api/events`; the newest page (or one where *Use it here* was pressed, `/api/pages/claim`) is active, older ones show "CBL Stems is open in another window" (the player unmounts, so it stops). A reconnecting old page doesn't take over.
- First-ever start: the Mac app shows a dialog while Python downloads (instead of a notification that's easy to miss); the Windows installer downloads Python itself (`uv python install 3.13`, shown in its progress list).
- Tested here (virtual screen, real start script, Chrome): start screen within 2 s, then the app; with a slow engine start (35 s) no extra tab; two pages: the older one steps aside, *Use it here* swaps back.

### 0.7.0 (15 Dec 2026): its own window; closing it quits
Owner asked why it isn't a "normal app" window. Option 1 chosen (Chrome/Edge app window, not a native webview):
- The launcher opens `--app=http://127.0.0.1:<port>/` in Chrome, else Edge, Brave or Chromium, with its own profile (`<support>/window`: remembers size/place, never touches the user's own browser). None installed, or the setting *Open in its own window* (Models screen) is off: a normal tab. If no page has connected 40 s after opening the window, a normal tab is opened too.
- **Closing the last window quits** (packaged app only): the engine counts pages holding `/api/events` (`PageWatch`); 10 s after the last one closes, and once no job is queued/running, it stops (a reload reconnects within the grace; a separation is never cut short). `/api/pages` tells the launcher a window is showing. Quit closes the window too.
- Icon for the window/taskbar: `ui/public/icon-*.png` + `manifest.webmanifest`.
- Tested here on a virtual screen (Xvfb) with Chrome and the real start script: the app opened as an app window (no tabs or address bar); closing it stopped engine + launcher; reopening showed the window again in 3 s; closing during a notes job let the job finish first; a reload within 10 s kept it running. Not testable here: Chrome/Edge on the owner's Mac and PC.

### 0.6.1 fix (14 Dec 2026): "The application CBL Stems is not open anymore"
Reopening the Mac app while it was still running (tab closed, not quit) gave that macOS message: the app's start script stayed running as the app's process, and a script can't answer macOS's "reopen" event. Now the script starts the launcher in the background and exits at once (10 ms), and the launcher holds a lock (`launcher.lock`) so a second start just opens the browser on the running one (also while setting up). Tested with the real start script here: open, open during setup, open while running, Quit.

### M6 Windows test (14 Dec 2026): works
The 0.6.0 installer worked on the RTX 2080 PC and separation ran smoothly on the GPU (CUDA PyTorch). Not tried yet: a Windows PC without NVIDIA (the CPU PyTorch path), and handing the files to a team member. Exact Windows timings not recorded yet (M0 table below).

### Owner's checklist for M6
1. Ctrl+C, `uv run cbl-stems app` (adds imageio-ffmpeg to uv.lock); commit + push uv.lock.
2. Build: `brew install makensis` once, then `uv run python packaging/build.py` (or ask Claude to build and drop the files in `dist/`).
3. **Mac:** unzip, drag to Applications, open (Open Anyway once). Time the first setup; go through the Welcome page; separate a song; Quit; open again (should be quick). Your own `uv run` setup is separate and keeps working.
4. **Windows (RTX 2080 PC):** run the installer; time the first setup (CUDA PyTorch); separate a song (and fill in the M0 Windows timings below). If you can, also try a PC without NVIDIA.
5. Give the files to one team member and watch them install it without help.

## M5 (model manager): built, owner's Mac test pending

M4 tested on the Mac: bass and vocal lines sit where they're played; guitar/piano a bit cluttered but useful; MIDI into Reaper works. Vertical zoom added after that test.

### M5 done (14 Dec 2026)
- **Models screen** (`#/models`, "Models" button in the library; `Models.tsx`, `model_manager.py`): every model with its stems, type, size, licence and notes; Download (progress, cancel, resumes a stopped download, tries the mirror), Check files (re-hash against the registry hash / the one recorded at first download / a hash prefix), Make default, Delete (asks; built-ins stay listed as "not downloaded", your own leave the list; songs keep their stems). Refused while a job uses the model.
- **Downloads and "add model" run on a second job thread** (`jobs.MODEL_KINDS`), so they don't wait behind a separation. A separation with a model that isn't downloaded queues the download itself and waits for it ("Waiting for the model to download").
- **Add a model, no code needed:** drop the `.yaml` + weights, or paste the two links (Hugging Face `/blob/` page links are turned into download links). The type is guessed from the file name or the settings in the `.yaml` (right for nearly all of vendor/msst's 50+ sample configs) and can be changed; the list of types is read from vendor/msst's code, so updating vendor/msst brings new types with no change here. Types needing an extra package say which (`uv add <package>`). The model is **test-loaded** (safe mode unless "trusted" under Advanced) before it's saved to `registry.local.yaml` with its hashes and links; on failure nothing is kept.
- **Settings:** the device for new separations (`data/settings.json`), preselected in the Separate dialog.
- **HTDemucs** (Meta): `htdemucs-6s` and `htdemucs` (4 stems) in the built-in list. demucs 4.1 no longer needs torchaudio; its helper Open-Unmix does, so its one needed file (`filtering.py`, MIT) is copied into `src/cbl_stems/openunmix_filtering/`. Meta's files are pickled, so they load in trusted mode, with their hash checked against the 8 characters Meta puts in the file name (`sha256_prefix`). Configs come from vendor/msst's repo at the pinned commit (full sha256). Tested here with stand-in weights in Meta's format (real weights: Meta's site is blocked from Claude's workspace): 6 stems, 20 s of audio in 57 s on 2 CPU cores.
  - The 4-stem **fine-tuned** HTDemucs from the plan is really 4 separate models (one per stem, 4× the time); the standard 4-stem model is used instead.
  - On the CPU, batches are now always 1 (HTDemucs's config asks for 8, which ran Claude's 8 GB workspace out of memory; batching doesn't speed up a CPU). `PYTORCH_ENABLE_MPS_FALLBACK=1` is set so an operation the Apple GPU lacks runs on the CPU instead of failing.
- **A/B in the song view:** the A/B button (or X) switches to the other separation at the same spot, still playing, same zoom; faders/mutes/solos carry over by stem name. Decoded stems of the last two separations stay in memory: the first switch decodes (1.6 s here), later ones take 0.2 s. A line under the title shows the model, device, time taken, how close the stems add back up to the original, and the date.
- Command line: `cbl-stems verify [MODEL]`, `cbl-stems delete-model MODEL`.
- **First Mac run failed to resolve:** demucs pins numpy < 2 on Intel Macs, and uv locks for every platform. Fixed with `[tool.uv] environments` (Apple Silicon Macs, Windows, Linux). Intel Macs were never possible anyway (torch >= 2.6 has no Intel Mac builds). Checked here: the lock resolves for all three, and demucs's compiled helpers (sphn, lameenc) have ready-made wheels for macOS arm64 and Windows on Python 3.13.

### Owner's checklist for M5 (on the Mac)
1. Ctrl+C, `uv run cbl-stems app` (installs demucs; commit uv.lock afterwards).
2. Library > **Models**: does BS-RoFormer SW show as Downloaded? Press **Check files**.
3. **Download** HTDemucs 6 stems (~55 MB). Then separate a song you know with it (it's the first real test of Meta's weights here) and compare with **A/B** (or X) while playing. Note the time it took (line under the title).
4. Try **Add a model** with a model from Hugging Face (e.g. a vocals Mel-RoFormer): drop the files, or paste the two links.
5. Delete the model you added; check the separations made with it still play.

## M4 (piano roll): done and tested on the Mac

M3 tested on the Mac: key change, cifra, PDF work; the owner isn't happy with the chord detection yet ("come back to it later"): see Future in CLAUDE.md.

### M4 done (14 Dec 2026)
- **Notes** (`notes.py`): Spotify's **Basic Pitch** for every pitched stem. Its 2 MB ONNX model and the note-building code are copied into `src/cbl_stems/basic_pitch/` (Apache 2.0) and run on onnxruntime: the `basic-pitch` package needs TensorFlow < 2.15, which has no Python 3.13 build. No download needed.
- Per-stem settings (`notes.SETTINGS`): bass and vocals limited to their range and cleaned to one note at a time (louder note wins); vocals also joined into sung notes (vibrato/wobble blips folded in). Piano/guitar/other keep chords.
- Checked on Cantai (C major): bass notes on the detected chord root or slash-bass note 98% of the time (chord tones 99%), out-of-key bass 0.3%; the vocal line reads as the tune (C4 down the scale to C3). 6–9 s per stem on Claude's 2-core workspace.
- The dedicated ByteDance piano model (in the original plan) is **not** used: its weights are on Zenodo, which Claude's workspace can't reach to test. Possible later upgrade if Basic Pitch's piano isn't good enough.
- `notes/<stem>.json` = `{"notes": [[start, end, midi, velocity], ...]}`; **MIDI** per stem (`mido`), at the detected BPM, transposed if the key is changed, with a fitting GM instrument.
- Job kind `notes` (Find notes / Again in the panel); `cbl-stems notes SONG [stems]` on the command line.
- **Piano roll panel** (between the lanes and the cifra): same time axis, zoom and scroll as the lanes (pinch/Cmd+scroll and sideways scroll work over it too), bar/beat lines, playhead; keyboard on the left; rows in the key's scale tinted (tonic stronger); click a stem to show it, Shift-click to overlay a second one (outlined); notes sounding now light up white and their keys in the stem colour; click a note for its name, stem, time, bar/beat and length (and jump there); follows the key change.
- **Vertical zoom** (owner's request after testing M4): slider with −/+ and **Fit** (all the notes in the panel height; the default); Option+scroll on the roll or pinch/Cmd+scroll over the keyboard zooms around the mouse; drag the bar under the roll to make the panel taller; octave names (C2, C3…) left of the keys at any zoom. Zoom and panel height are remembered in the browser.
- Owner's M4 test: bass and vocals sit where they're played; guitar/piano a bit cluttered (not as clean as RipX) but useful; MIDI drags into Reaper fine.
- New dependencies: onnxruntime (already came with faster-whisper), mido. **uv.lock updates on the first run.**

### Owner's checklist for M4 (on the Mac)
1. Ctrl+C, `uv run cbl-stems app`; commit uv.lock afterwards.
2. Open a song, **Find notes** (all stems; time it).
3. Bass and vocals: do the lines look right while playing? Try a song you know the bass line of.
4. Piano/guitar: useful, or too cluttered? (If piano is poor, we can try the dedicated piano model.)
5. MIDI: drag one into a DAW; check it plays the line and lines up with the song.


M2 was tested on the Mac and works (owner: chords useful but some a bit early / a few wrong: leave for now; slow-down, click, zoom, 6/8 good).
Milestones renumbered: M3 = key change + cifra (owner's request), M4 = piano roll, M5 = model manager, M6 = packaging.

### M3 done (14 Dec 2026)
- **Key change** −6…+6 semitones (keys , and . or the Key −/+ buttons), together with speed. The player switches to the Signalsmith node whenever speed ≠ 100% or key ≠ 0. Key, chord strip, current chord and cifra are shown in the new key, spelled for it (`music.ts` / `music.py`). Checked in headless Chrome with test tones: +2 → 494 Hz from 440, −5 → 330 Hz, also at 85% speed and after stop/play.
- **Exports in the new key/speed** (Export dialog: "use the player's settings"): `export.retune` with `python-stretch` (Signalsmith's own Python wrapper, MIT), all stems in one multichannel pass so they still line up. Test: +2 st / 80% gives 494 Hz and a 25% longer file; stems identical in timing.
- **Lyrics** (`lyrics.py`): faster-whisper `large-v3-turbo` (int8 on the CPU on Macs; CUDA if available) on the **vocals stem**, word timestamps, VAD on, no conditioning on previous text (songs repeat). Model downloaded into `data/models/whisper/` on first use (~1.6 GB). Runs in a **child process** (`python -m cbl_stems.lyrics`): CTranslate2 and PyTorch both ship OpenMP and can crash together on macOS; also frees the model's memory. **Not tested with the real model yet** (Hugging Face is blocked from Claude's workspace).
- **Pasted lyrics:** "[Refrão]"-style lines become headings, blank lines verse breaks. Words are lined up with what Whisper heard (difflib on accent-free lower-case words); unmatched words get times in between.
- **Cifra** (`cifra.py`): each chord change goes on the word sung at that moment (a chord up to 0.35 s early still counts), chords up to 1.2 s before a line go on its first word, earlier ones become an interlude `| A | E |`. The chord playing when a verse starts is always shown. Plain text (chords padded so they never overlap) and A4 PDF (reportlab; chords bold, amber).
- **Cifra panel** under the lanes: Find lyrics (language: detect / pt / en / es), Paste lyrics, follows playback (current line highlighted, scrolls), click a word to play from there; Edit chords mode (click a word or interlude, type chords as shown: they're stored in the original key); Capo 0–7 (shows the chord shapes); Copy text; PDF; Rebuild (asks first if edited).
- New dependencies: python-stretch, faster-whisper, reportlab. **uv.lock needs updating on the Mac** (the first `uv run` does it; commit it).

### M3 first test (14 Dec 2026) and fixes
- Owner: works mostly well. Whisper "did an ok job" (Cantai, pt, large-v3-turbo). Pasting lyrics from Google worked badly, "Rebuild" seemed to do nothing, and chords didn't sit over the right words.
- Cause 1: the Google lyrics were a **different version** from the recording (only 28% of the words are sung). Unmatched words get guessed times, so chords piled up. "Rebuild" rebuilt from the same pasted text.
- Cause 2: chords were placed at the start of a word; in "a-CO-lhe" the F is on "co", so it looked early.
- Fixes:
  - **Chords sit on the syllable** where they're played: rough pt/en syllable split (`cifra.syllable_starts`) + syllable start times from the vocal onsets in the vocals stem (`syllable_times`). Chords inside words are stored as `{"c": name, "i": index}` (old plain names still read).
  - **Whisper lines split into phrases** (commas, pauses, ≤9 words; a lone held word joins the next line).
  - **Lyrics… starts from what was heard** (split into lines), so the usual job is correcting a few words; **"Start from what was heard"** drops pasted lyrics. A **warning** shows when under 70% of pasted words are found in the singing.
  - **Edit chords** now edits a whole line ChordPro-style (`Can[C]tai que o Sal[G]vador`), words included; words keep their times if unchanged, otherwise the line's time is shared out. Chords typed in the shown key/capo are stored in the original key (server side).
  - "Rebuild" is now **"Reset chords"** (detected chords on the current lyrics; asks first if edited).

### Owner's checklist for M3 (on the Mac)
1. Ctrl+C, `uv run cbl-stems app` (installs the new packages, updates uv.lock).
2. Key: play a song, press . and , : does it sound right and stay in sync? Any artefacts on vocals?
3. Cifra: on a separated song, choose the language, **Find lyrics** (first time downloads ~1.6 GB). Time it. How good are the words? Then paste the real lyrics and check the chords land on the right words.
4. PDF and Copy text: check the layout; try a capo.
5. Export a mix at +2 and 85%: does it match what you heard?


### M2 done (14 Dec 2026)
- **Beat grid:** Beat This! (CPJKU, MIT), copied into `src/cbl_stems/beat_this/` (model + post-processing only). Its spectrogram needed torchaudio; `beats.log_mel` does the same with plain PyTorch and matches torchaudio exactly (test). Weights: `data/models/beat-this/final0.ckpt` (80 MB, downloaded on first use, sha256 recorded).
- **Grid clean-up:** the model's own peak picking gave double-speed bars in busy 8th-note sections (Falai went 98 → 200 BPM in places). `beats.clean_grid` now runs a dynamic-programming beat tracker on the model's activations with the dominant beat period, then a Viterbi over "beat of the bar" for downbeats (bars of 3 or 4; an odd short bar is allowed). Falai: 437 beats, 110 bars, 98.1 BPM steady, 4/4, 108 of 109 bars have 4 beats.
- **BPM** = mean of typical beat gaps; "drifts X–Y" when the 8-beat local tempo moves more than 4%. **Time signature** = most common beats per bar.
- **Key:** chroma of the stems without drums vs Krumhansl key profiles (Temperley available). `cbl-stems analyse SONG --compare-key` prints every method, plus Essentia's if run with `uv run --with essentia ...`. Falai: B major (from the 60 s stems). **Not yet checked against known keys: waiting on the owner's list.**
- **Chords (added at the owner's request):** `chords.py`. Per-beat chroma of guitar+piano+bass+other, matched against major/minor/7/maj7/m7/sus2/sus4 shapes on 12 roots, bass stem bonus for the root, small bonus for chords in the key, Viterbi smoothing (changing costs less on beat 1, then beat 3). Slash chords when the bass sits on the 3rd/5th for most of a chord. Spelled with flats in flat keys. v1, template-based: check on real songs; a trained chord model is the next step if needed.
- **Analysis jobs:** run automatically after every separation; "Analyse" / "Re-analyse" buttons for others. `cbl-stems analyse SONG` on the command line.
- **Player:** bar-number ruler + beat/bar lines, chord strip (current chord highlighted; click to jump), info strip (BPM, time sig, key, current → next chord), bar·beat display. A–B loop: drag on the ruler (snaps to bar/beat/off; Shift = no snap), A/B keys at the playhead, L toggles. Speed 50–120% without pitch change: Signalsmith Stretch, ONE 12-channel node so all stems stay locked; at exactly 100% the original buffers play untouched. Click on the detected beats (accent on 1) with its own volume, routed around the master. Loop/snap/speed/click are saved per song (`project.json` → `ui`). Export's range starts as the loop when one is set.
- Tested in headless Chrome: loop wraps correctly at 100% and 80%; audio level at 90% matches 100% (−0.2 dB); stems and click both reach the output; memory 127 MB for 60 s of 6 stems, doubled (254 MB) once a speed change creates the stretch copy.
- Known limit: on a very short excerpt of a busy section the tempo can come out doubled (an 8 s clip of Falai gave 196 BPM). Whole songs are fine.

### Fixes after the first M2 test (14 Dec 2026)
- **The engine kept running the M1 code after the update** (Python loads its code once at start; the pages are read from disk each time). The new Analyse button then reached the old engine, which ignored "analyse" and separated again. Now: the engine notices when its files change and the page shows "restart the app"; requests with unknown fields are refused instead of being half-understood; if beat tracking fails on the Apple GPU it retries on the CPU.
- **Zoom** (owner's request): − / + / Fit beside the ruler, keys + − 0, pinch or Cmd+scroll zooms around the mouse, sideways scroll pans, a scrollbar under the lanes; the view follows the playhead while playing (turning the page). Waveforms keep 100 peaks per second, so zooming in shows detail.

### Second M2 test (14 Dec 2026): works; keys checked
- Owner: chords useful ("some a bit early, a few mismatches, generally works well"); slow-down, click and zoom work well. Analysis on the Apple GPU takes 5–19 s per song.
- **Key test** (stems without drums; every method agrees, high confidence):

| Song | Owner said | librosa KK | librosa Temperley | Essentia bgate / edma / temperley / KK |
|---|---|---|---|---|
| Cantai que o Salvador chegou | C | C major | C major | C major (all four) |
| Josue Avila - O Holy Night | Eb | **A major** | A major | A major (all four) |
| Passion - O Come All Ye Faithful | A | **Eb major** | Eb major | Eb major (all four) |

  Holy Night and O Come All Ye Faithful look swapped in the owner's list (asked him to confirm). If confirmed, all methods are 3/3; we keep librosa + Krumhansl (no extra dependency).
- **"Chords early":** chord changes line up with bass-note onsets in the stems (median −0.03 to 0.00 s on all three songs), so the detection isn't early. The display was: the playhead used the audio clock, which runs ahead of the speakers by the output latency (tens of ms; 150–250 ms on Bluetooth/AirPods). The playhead, bar/beat and current chord now follow what is actually heard (`getOutputTimestamp`), and the footer shows the measured output delay.
- Restarting with Ctrl+C sometimes moved the app to port 8766 (the port was still marked busy for a moment); it now reuses 8765.
- **6/8 and 12/8 (owner: "we do a lot of 3/4 and 6/8"):** `analysis.metre_options`. When Beat This! gives bars of 3, we also build a 6/8 reading (each group of three eighths = one dotted-quarter beat, two per bar; bar 1 = where the bass hits harder and chords change). Default 6/8 when the pulse is fast (≥160) or nothing splits it in two (≥105 BPM); otherwise 3/4. Bars of 4 at ≤110 BPM also get 12/8 and 6/8 readings (12/8 by default when the beat splits in three). The time signature is a drop-down in the song view (bars, click, loop snap follow it), saved per song. In 6/8 the chords are found again on the dotted-quarter grid (O Holy Night: 211 → 136 chord changes, now on bars/half-bars).
  - O Holy Night → 6/8 at 59 BPM ✓. Se Cristo Comigo Vai → 6/8 at 46 (3/4 at 138 offered): owner to confirm. Cantai and O Come All Ye Faithful → 4/4 ✓.
- Fixed a test race: the analysis after a separation is now queued before the separation shows as done.

### Owner's checklist for M2 (on the Mac)
1. **Restart** `uv run cbl-stems app` (Ctrl+C first if it's running), open a song, press **Analyse**/**Re-analyse** (or `uv run cbl-stems analyse falai`), and note the time on the Apple GPU.
2. Turn the click on: does it sit on the beat all the way through? Do the bar numbers start on the real "1"?
3. Loop a section (drag on the ruler), play at 70–80%: any artefacts, any drift between stems? Does the loop restart cleanly?
4. Chords: how close are they? Note the wrong ones (a chord sheet for comparison helps).
5. Key check: a few songs with known keys, `uv run --with essentia cbl-stems analyse "song" --compare-key`, so we keep the most accurate method.

### Next
All planned milestones are built. Waiting: the owner's tests of M5 and M6; better chords; maybe the browser "team edition" test.

---

## M1 (player): done and tested on the Mac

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
