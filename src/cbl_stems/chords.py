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

SHARP_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
FLAT_NAMES = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"]
FLAT_KEYS = {"F major", "Bb major", "Eb major", "Ab major", "Db major", "Gb major",
             "D minor", "G minor", "C minor", "F minor", "Bb minor", "Eb minor"}

CHANGE_COST = 0.25          # score units; how reluctant the chord is to change
DOWNBEAT_DISCOUNT = 0.4     # changes on beat 1 cost 40% of that
NO_CHORD_SCORE = 0.55       # "N" (no chord) wins when nothing fits better than this
CHROMA_POWER = 0.5          # square root: one loud note shouldn't outweigh the rest of the chord


def _templates() -> tuple[list[tuple[int, str]], np.ndarray, np.ndarray]:
    labels, rows, bias = [], [], []
    for root in range(12):
        for name, (intervals, b) in CHORD_TYPES.items():
            t = np.zeros(12)
            for iv in intervals:
                t[(root + iv) % 12] = NOTE_WEIGHTS.get(iv, 0.7)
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


def detect(harmony: np.ndarray, bass: np.ndarray | None, beats: np.ndarray, beat_numbers: list[int],
           key_name: str | None, sr: int = SR) -> list[dict]:
    """harmony / bass: mono audio. Returns chord segments [{start, end, chord, root, quality, bass}]."""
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

    labels, templates, bias = _templates()
    score = norm @ templates.T + bias                         # (beats, chords)
    if bass is not None:
        bchroma = beat_chroma(bass, beats, sr)
        bass_pc = bchroma.argmax(axis=1)
        bass_strength = bchroma.max(axis=1) / np.maximum(bchroma.sum(axis=1), 1e-9)
        roots = np.array([r for r, _ in labels])
        score += 0.10 * (roots[None, :] == bass_pc[:, None]) * np.clip(bass_strength * 2, 0, 1)[:, None]
    else:
        bass_pc, bass_strength = None, None
    diatonic = _diatonic(key_name)
    score += 0.03 * np.array([lab in diatonic for lab in labels])[None, :]

    # Add "no chord" as the last option.
    n_chords = len(labels)
    score = np.concatenate([score, np.full((len(beats), 1), NO_CHORD_SCORE)], axis=1)
    score[~loud, :n_chords] -= 1.0

    path = _viterbi(score, numbers)

    # Beats -> segments
    ends = np.append(beats[1:], min(duration, beats[-1] + (beats[-1] - beats[-2])))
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


def detect_for_song(slug: str, beats, beat_numbers, key_name, log: Callable[[str], None] = print) -> dict:
    audio = harmony_audio(slug)
    if audio is None:
        return {"segments": [], "source": "none (separate the song first)"}
    harmony, bass, source = audio
    return {"segments": detect(harmony, bass, np.asarray(beats), beat_numbers, key_name), "source": source,
            "method": "chord shapes on the beat grid + smoothing (v1)"}
