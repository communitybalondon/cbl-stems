"""Chord detection on the beat grid (first version: chord shapes + smoothing).

How it works, step by step:
1. Take the separated stems that play harmony: guitar, piano, bass, other
   (no drums, no vocals: the melody adds notes that aren't in the chord).
2. For every beat, measure how much of each of the 12 notes (C, C#, ... B) is
   sounding: a "chroma" vector.
3. Compare it with chord shapes (major, minor, 7, maj7, m7, sus2, sus4) on all
   12 roots. The bass stem adds a bonus when its note is the chord's root, and
   chords that belong to the song's key get a small bonus.
4. Smooth over time (Viterbi): changing chord costs a little, less on a
   downbeat, so a passing note doesn't make the chord flicker.
5. Join beats with the same chord into segments; if the bass sits on the 3rd or
   5th for most of a segment, it becomes a slash chord (G/B).

"Original + notes" (engine "v1notes", 0.8.1) adds the notes found for the piano roll as
extra evidence: per beat, which notes the piano plays (a struck note counts more than one
held over) joins the sound-based measure in step 2, the bass line's note replaces the
guess from the bass stem's sound in step 3, and major/minor shapes allow an added 9th
(worship voicings). The notes are found first if they aren't yet. Without notes
(engine "v1", "Original") everything is exactly as before.

Good enough for learning and preparing chord sheets on typical worship songs.
If it struggles on real songs, the next step is a trained chord model.
"""

from __future__ import annotations

from typing import Callable

import numpy as np

from . import audio_io, library

SR = 22050
HOP = 512

# Intervals above the root, and a small preference for simpler chords.
CHORD_TYPES: dict[str, tuple[list[int], float]] = {
    "": ([0, 4, 7], 0.06),
    "m": ([0, 3, 7], 0.06),
    "7": ([0, 4, 7, 10], 0.0),
    "maj7": ([0, 4, 7, 11], 0.0),
    "m7": ([0, 3, 7, 10], 0.0),
    "sus4": ([0, 5, 7], 0.0),
    "sus2": ([0, 2, 7], 0.0),
}
NOTE_WEIGHTS = {0: 1.0, 3: 1.0, 4: 1.0, 7: 0.8}   # root, thirds, fifth; other tones 0.7
# Worship keyboard voicings add the 9th (2nd) to plain chords all the time (B add9 = B C# D# F#);
# a little room for it in the major/minor shapes keeps "B add9" from reading as F#sus4 or C#m7.
ADDED_NINTH = 0.35

SHARP_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
FLAT_NAMES = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"]
FLAT_KEYS = {"F major", "Bb major", "Eb major", "Ab major", "Db major", "Gb major",
             "D minor", "G minor", "C minor", "F minor", "Bb minor", "Eb minor"}

CHANGE_COST = 0.25          # score units; how reluctant the chord is to change
DOWNBEAT_DISCOUNT = 0.4     # changes on beat 1 cost 40% of that
NO_CHORD_SCORE = 0.55       # "N" (no chord) wins when nothing fits better than this
CHROMA_POWER = 0.5          # square root: one loud note shouldn't outweigh the rest of the chord
NOTE_STEMS = ("piano", "bass")   # stems whose notes are used as evidence (guitar notes are too messy)
NOTE_WEIGHT = 0.6           # piano notes next to the sound itself (1.0 would count them the same)
STRUCK_BONUS = 1.5          # a note struck in this beat counts more than one held over from before
BASS_BONUS = 0.10           # score for a chord whose root is the bass note
BASS_BONUS_NOTES = 0.16     # ...when the bass line's notes are known (more reliable, and needed to choose
                            # between look-alikes such as B add9 and F#sus4, which have the same notes)


def _templates(added_ninth: bool = False) -> tuple[list[tuple[int, str]], np.ndarray, np.ndarray]:
    labels, rows, bias = [], [], []
    for root in range(12):
        for name, (intervals, b) in CHORD_TYPES.items():
            t = np.zeros(12)
            for iv in intervals:
                t[(root + iv) % 12] = NOTE_WEIGHTS.get(iv, 0.7)
            if added_ninth and name in ("", "m"):
                t[(root + 2) % 12] = ADDED_NINTH
            labels.append((root, name))
            rows.append(t / np.linalg.norm(t))
            bias.append(b)
    return labels, np.array(rows), np.array(bias)


def _diatonic(key_name: str | None) -> set[tuple[int, str]]:
    """(root, quality) of the triads in the key, e.g. G major: G, Am, Bm, C, D, Em."""
    if not key_name:
        return set()
    tonic_name, mode = key_name.split()
    names = FLAT_NAMES if tonic_name in FLAT_NAMES and tonic_name not in SHARP_NAMES else SHARP_NAMES
    tonic = names.index(tonic_name) if tonic_name in names else SHARP_NAMES.index(tonic_name)
    if mode == "major":
        degrees = [(0, ""), (2, "m"), (4, "m"), (5, ""), (7, ""), (9, "m")]
    else:
        degrees = [(0, "m"), (3, ""), (5, "m"), (7, "m"), (7, ""), (8, ""), (10, "")]
    return {((tonic + d) % 12, q) for d, q in degrees}


def beat_chroma(mono: np.ndarray, beats: np.ndarray, sr: int = SR) -> np.ndarray:
    """(beats, 12): average chroma between each beat and the next."""
    import librosa

    chroma = librosa.feature.chroma_cqt(y=mono.astype(np.float32), sr=sr, hop_length=HOP, norm=None)
    times = np.arange(chroma.shape[1]) * HOP / sr
    edges = np.append(beats, beats[-1] + (beats[-1] - beats[-2] if len(beats) > 1 else 0.5))
    out = np.zeros((len(beats), 12))
    for i in range(len(beats)):
        m = (times >= edges[i]) & (times < edges[i + 1])
        if m.any():
            out[i] = chroma[:, m].mean(axis=1)
    return out


def _beat_ends(beats: np.ndarray, duration: float) -> np.ndarray:
    return np.append(beats[1:], min(duration, beats[-1] + (beats[-1] - beats[-2] if len(beats) > 1 else 0.5)))


def notes_per_beat(notes: list, beats: np.ndarray, ends: np.ndarray, offset: float = 0.0) -> np.ndarray:
    """(beats, 12): how much of each note name sounds in each beat, from a note list
    [[start, end, midi, velocity], ...]: the share of the beat it covers, louder and
    freshly struck notes counting more."""
    out = np.zeros((len(beats), 12))
    for s, e, p, v in notes:
        s, e = s + offset, e + offset
        i0 = int(np.searchsorted(ends, s, side="right"))
        i1 = int(np.searchsorted(beats, e, side="left"))
        for i in range(i0, min(i1, len(beats))):
            overlap = min(e, ends[i]) - max(s, beats[i])
            if overlap <= 0:
                continue
            w = overlap / max(ends[i] - beats[i], 1e-3) * (0.5 + 0.5 * v)
            if beats[i] <= s < ends[i]:
                w *= STRUCK_BONUS
            out[i, int(round(p)) % 12] += w
    return out


def bass_per_beat(notes: list, beats: np.ndarray, ends: np.ndarray, offset: float = 0.0):
    """(note name per beat, how sure 0..1) from the bass line: the note covering most of the beat."""
    cover = notes_per_beat(notes, beats, ends, offset)
    return cover.argmax(axis=1), np.clip(cover.max(axis=1), 0, 1)


def detect(harmony: np.ndarray, bass: np.ndarray | None, beats: np.ndarray, beat_numbers: list[int],
           key_name: str | None, sr: int = SR, piano_notes: list | None = None,
           bass_notes: list | None = None) -> list[dict]:
    """harmony / bass: mono audio; piano_notes / bass_notes: optional note lists (see notes.py).
    Returns chord segments [{start, end, chord, root, quality, bass}]."""
    beats = np.asarray(beats, dtype=float)
    duration = len(harmony) / sr
    keep = beats < duration - 0.05
    beats = beats[keep]
    numbers = list(np.asarray(beat_numbers)[keep]) if len(beat_numbers) == len(keep) else [0] * len(beats)
    if len(beats) < 2:
        return []

    chroma = beat_chroma(harmony, beats, sr)
    energy = chroma.sum(axis=1)
    loud = energy > 0.02 * np.percentile(energy, 90)
    shaped = chroma ** CHROMA_POWER
    norm = shaped / np.maximum(np.linalg.norm(shaped, axis=1, keepdims=True), 1e-9)
    ends = _beat_ends(beats, duration)
    if piano_notes:
        played = notes_per_beat(piano_notes, beats, ends) ** CHROMA_POWER
        has = played.sum(axis=1) > 0.05
        played = played / np.maximum(np.linalg.norm(played, axis=1, keepdims=True), 1e-9)
        mixed = norm + NOTE_WEIGHT * played * has[:, None]
        norm = mixed / np.maximum(np.linalg.norm(mixed, axis=1, keepdims=True), 1e-9)

    labels, templates, bias = _templates(added_ninth=bool(piano_notes or bass_notes))
    score = norm @ templates.T + bias                         # (beats, chords)
    roots = np.array([r for r, _ in labels])
    bass_pc, bass_strength = None, None
    if bass is not None:
        bchroma = beat_chroma(bass, beats, sr)
        bass_pc = bchroma.argmax(axis=1)
        bass_strength = np.clip(bchroma.max(axis=1) / np.maximum(bchroma.sum(axis=1), 1e-9) * 2, 0, 1)
    if bass_notes:
        # The bass line's own notes are clearer than the sound; keep the sound's guess where it plays nothing.
        npc, nstrength = bass_per_beat(bass_notes, beats, ends)
        use = nstrength > 0.2
        if bass_pc is None:
            bass_pc, bass_strength = npc, nstrength * use
        else:
            bass_pc = np.where(use, npc, bass_pc)
            bass_strength = np.where(use, np.clip(nstrength * 1.5, 0, 1), bass_strength)
    if bass_pc is not None:
        bonus = BASS_BONUS_NOTES if bass_notes else BASS_BONUS
        score += bonus * (roots[None, :] == bass_pc[:, None]) * bass_strength[:, None]
    diatonic = _diatonic(key_name)
    score += 0.03 * np.array([lab in diatonic for lab in labels])[None, :]

    # Add "no chord" as the last option.
    n_chords = len(labels)
    score = np.concatenate([score, np.full((len(beats), 1), NO_CHORD_SCORE)], axis=1)
    score[~loud, :n_chords] -= 1.0

    path = _viterbi(score, numbers)

    # Beats -> segments
    names = FLAT_NAMES if key_name in FLAT_KEYS else SHARP_NAMES
    segments: list[dict] = []
    i = 0
    while i < len(beats):
        j = i
        while j + 1 < len(beats) and path[j + 1] == path[i]:
            j += 1
        c = path[i]
        if c == n_chords:
            seg = {"start": round(float(beats[i]), 3), "end": round(float(ends[j]), 3), "chord": "N",
                   "root": None, "quality": None, "bass": None}
        else:
            root, quality = labels[c]
            chord = names[root] + quality
            slash = None
            if bass_pc is not None:
                pcs = bass_pc[i:j + 1]
                w = bass_strength[i:j + 1]
                hist = np.bincount(pcs, weights=w, minlength=12)
                top = int(hist.argmax())
                chord_tones = {(root + iv) % 12 for iv in CHORD_TYPES[quality][0]}
                if top != root and top in chord_tones and hist[top] > 0.6 * hist.sum():
                    slash = names[top]
            seg = {"start": round(float(beats[i]), 3), "end": round(float(ends[j]), 3),
                   "chord": chord + (f"/{slash}" if slash else ""), "root": names[root], "quality": quality,
                   "bass": slash or names[root]}
        if segments and segments[-1]["chord"] == seg["chord"]:
            segments[-1]["end"] = seg["end"]
        else:
            segments.append(seg)
        i = j + 1
    return segments


def _change_factor(beat_number: int) -> float:
    """Chords usually change on beat 1, sometimes on beat 3, rarely elsewhere."""
    if beat_number == 1:
        return DOWNBEAT_DISCOUNT
    if beat_number == 3:
        return 0.7
    return 1.3


def _viterbi(score: np.ndarray, beat_numbers) -> np.ndarray:
    n, k = score.shape
    delta = score[0].copy()
    back = np.zeros((n, k), dtype=int)
    for i in range(1, n):
        cost = CHANGE_COST * _change_factor(beat_numbers[i])
        best_prev = int(delta.argmax())
        switch = delta[best_prev] - cost
        stay = delta
        choose_switch = switch > stay
        back[i] = np.where(choose_switch, best_prev, np.arange(k))
        delta = np.maximum(stay, switch) + score[i]
    path = np.zeros(n, dtype=int)
    path[-1] = int(delta.argmax())
    for i in range(n - 1, 0, -1):
        path[i - 1] = back[i, path[i]]
    return path


def harmony_audio(slug: str) -> tuple[np.ndarray, np.ndarray | None, str] | None:
    """(harmony, bass, description) from the song's full-song stems, or None if there are none."""
    folder = library.song_dir(slug)
    summary = library.song_summary(folder)
    full_runs = [r for r in summary["runs"] if not r["excerpt"]]
    run = next((r for r in full_runs if r["name"] == summary["run"]), full_runs[0] if full_runs else None)
    if not run:
        return None
    parts = [s for s in run["stems"] if s not in ("drums", "vocals")]
    if not parts:
        return None
    harmony = None
    bass = None
    for s in parts:
        a = audio_io.load(library.stem_file(slug, run["name"], s), SR, 2).mean(axis=0)
        harmony = a if harmony is None else harmony[: len(a)] + a[: len(harmony)]
        if s == "bass":
            bass = a
    return harmony, bass, f"stems ({run['model_name']}): {', '.join(parts)}"


def song_notes(slug: str, log: Callable[[str], None] = print) -> dict[str, list]:
    """The piano and bass notes of the song's chosen separation, finding them first if needed.
    {stem: notes in song time}; a stem the separation doesn't have is left out.
    Notes found here are kept apart (notes.FOR_CHORDS): the piano roll only shows what was asked for."""
    from . import notes as note_finder

    folder = library.song_dir(slug)
    summary = library.song_summary(folder)
    run = next((r for r in summary["runs"] if r["name"] == summary["run"]), None)
    if not run:
        return {}
    wanted = [s for s in NOTE_STEMS if s in run["stems"]]

    def known(stem: str) -> dict | None:
        """The notes the song shows, else the ones found for the chords before."""
        for data in (note_finder.read(slug, stem), note_finder.read_for_chords(slug, stem)):
            if data and data.get("run") == run["name"]:
                return data
        return None

    missing = [s for s in wanted if not known(s)]
    if missing:
        log(f"Listening to the {' and '.join(missing)} for the chords")
        try:
            note_finder.transcribe(slug, missing, run["name"], for_chords=True, log=lambda *_: None)
        except Exception as e:  # the chords still work without them
            log(f"  couldn't find the notes: {e}")
    out = {}
    for s in wanted:
        data = known(s)
        if data:
            start = float(data.get("start") or 0.0)
            out[s] = [[a + start, b + start, p, v] for a, b, p, v in data["notes"]]
    return out


def detect_for_song(slug: str, beats, beat_numbers, key_name, log: Callable[[str], None] = print,
                    use_notes: bool = False) -> dict:
    audio = harmony_audio(slug)
    if audio is None:
        return {"segments": [], "source": "none (separate the song first)"}
    harmony, bass, source = audio
    found = song_notes(slug, log) if use_notes else {}
    segments = detect(harmony, bass, np.asarray(beats), beat_numbers, key_name,
                      piano_notes=found.get("piano"), bass_notes=found.get("bass"))
    used = [s for s in NOTE_STEMS if s in found]
    if use_notes and not used:
        raise RuntimeError("no piano or bass notes for this separation")
    return {"segments": segments, "source": source + (f" + {' and '.join(used)} notes" if used else ""),
            "method": "chord shapes on the beat grid + smoothing" + (f" + {' and '.join(used)} notes" if used else " (v1)")}
