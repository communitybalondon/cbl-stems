# CBL Stems release notes

What each version brings, in a few lines: the app shows the section for the version on offer
next to its Update button. packaging/build.py copies the section into dist/ and refuses to
build without one. Newest first.

## 0.13.1

- Notes are now found only when you ask. Separating gives you the stems, beats, key and chords. Press Find notes on the Piano roll or Scores tab and tick the tracks you want.
- When separating, tick "Find the notes too" if you want them for every track straight away.
- New songs start with the Original + notes chords. Your other songs keep the chord finder they have.

## 0.13.0

- Export for web: in Export, open Advanced to turn a song into a small folder (about 6 MB per stem for a six-minute song) for the web version. Put it on a website and the team can play, slow down, change key, and see the notes, scores and chords in a browser, with nothing to install.
- "Try it here" opens the web version on this computer first.

## 0.12.1

- Piano roll: press Zoom window, next to Fit, and draw a box to zoom into it.
- In the dark theme, tracks now have their stem's colour behind the waveform, as in the light one.
- Click the word Bars to hide or show the bar numbers. Grid lines are half as strong, and a gold line separates the chords from the tracks.
- Models > Note engines says more clearly how to add a MuScriptor file.

## 0.12.0

- New look, in light and dark: the sun or moon at the top switches, and the app remembers. It starts with your computer's setting.
- A song is now one fixed screen. Stems, Piano roll, Scores and Chords are tabs, play stays at the bottom, and nothing moves while a song loads.
- Each track has buttons that open its notes or its score. Zoom across and up and down with the buttons or sliders; the grid can show bars, beats or nothing.
- The Practice panel has speed, key, loop and click. The speed buttons stop at 90, 75, 50 and 25%, and speed or key changes colour when it isn't the song's own.
- Chords fill the screen in columns that follow the song, with the text as big as you like.

## 0.11.1

- Three more note engines to compare, in each stem's menu in the piano roll: MuScriptor (large) for any stem,
  and ByteDance and Aria-AMT for pianos (also the piano and electric piano split from the keys).
- ByteDance (172 MB) and Aria-AMT (447 MB) download the first time you use them. MuScriptor large (5.5 GB) needs its own
  conditions accepted on its Hugging Face page first: there's a link in Models > Note engines.
- Your default engines haven't changed. Big downloads now show how far they are.

## 0.11.0

- New: split a stem further. Press Split on the Guitar track for electric and acoustic guitar, or on Piano or Other
  for the keys: piano, organ, synth, electric piano, and Rest for everything else. It works on songs you've already separated.
- The parts sit under their own track, each with volume, pan, mute, solo and piano roll. The track above works on all of them.
  Export, key change and the score (guitars and pianos) use them too. Join goes back; splitting again is then instant.
- It's slow: about as long as separating the whole song, for each instrument. You can keep playing meanwhile.
  Each instrument needs a 78 MB download the first time.
- For the keys, tick only what the song has: leaving out a synth that isn't there keeps the organ whole.
  An instrument that's hardly there goes into Rest.

## 0.10.1

- Score: piano on a grand staff, guitar as rhythm slashes under the chord names, and a Tab switch for bass
  (5-string, B E A D G). Bars per line can be set (Auto, 2 to 8).
- Fixed: bass (and low voices) in the downloaded MusicXML were marked to sound two octaves down instead of one.
- The Stems, Piano roll, Score and Cifra sections fold up (click their titles), and stay the way you left them.
- Songs whose notes were found before MuScriptor became the default get a "Find with MuScriptor" button in the piano roll.

## 0.10.0

- New: the Score panel (below the piano roll). Sheet music for the vocals (a lead sheet: melody, lyrics, chords)
  and the bass (bass clef, 5-string range), written on the song's own beats, so a live tempo still lands in the bars.
- Rhythm: Detailed, Simple or Very simple. The score follows the key change, and the cursor follows what you hear;
  click a note to jump there.
- Download it as MusicXML (opens in MuseScore, free, to fix details) or Print / save as PDF.
- Piano (grand staff) and guitar (chord slashes) come next.

## 0.9.5

- Models > Note engines: get MuScriptor without the Terminal. Either add the copy from the church's shared folder
  (it's checked before it's used), or paste a Hugging Face access token. Both ask you to accept MuScriptor's conditions.

## 0.9.4

- Find notes now uses MuScriptor (medium) for piano, guitar, bass and vocals; "other" stays on Basic Pitch.
  Songs whose notes were found before keep showing them until you press Find again or pick an engine.
- If MuScriptor can't run on a computer (no Hugging Face sign-in, licence not accepted, offline), those stems use
  Basic Pitch instead, and the job says so.

## 0.9.3

- Controls sit next to what they change: each stem lane has a 🎹 button that opens its notes in the piano roll.
- In the piano roll, each stem's button has its own menu for how its notes are found (Basic Pitch, Transkun, MuScriptor).
  Compare, Hear notes, MIDI and Find again are on the same row.
- The chord finder (Original, Original + notes, Jiang, BTC) is now at the start of the chord rows, not up by BPM and Key.

## 0.9.2

- After an update, the Library shows once what's new (like this).
- The first update installed with the Update button: if you're reading this in the app, it works.

## 0.9.1

- CBL Stems now updates itself: it checks for new versions and shows an Update button in the Library.
- Note engines (0.9.0): choose how each stem's notes are found (Basic Pitch, Transkun for piano,
  MuScriptor), compare two side by side, and hear the notes.
