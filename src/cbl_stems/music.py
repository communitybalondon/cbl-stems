"""Note names, keys and chord transposition (same rules as ui/src/music.ts)."""

from __future__ import annotations

import re

SHARPS = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
FLATS = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"]
PC = {"C": 0, "C#": 1, "Db": 1, "D": 2, "D#": 3, "Eb": 3, "E": 4, "Fb": 4, "E#": 5, "F": 5, "F#": 6,
      "Gb": 6, "G": 7, "G#": 8, "Ab": 8, "A": 9, "A#": 10, "Bb": 10, "B": 11, "Cb": 11, "B#": 0}
FLAT_KEYS = {"F major", "Bb major", "Eb major", "Ab major", "Db major", "Gb major",
             "D minor", "G minor", "C minor", "F minor", "Bb minor", "Eb minor"}
MAJOR_NAMES = ["C", "Db", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
MINOR_NAMES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "G#", "A", "Bb", "B"]

_CHORD = re.compile(r"^([A-G][#b]?)([^/]*)(?:/([A-G][#b]?))?$")


def transpose_key(key: str, semitones: int) -> str:
    """'G major' + 2 -> 'A major'."""
    parts = key.split()
    if len(parts) != 2 or parts[0] not in PC or not semitones:
        return key
    tonic, mode = parts
    pc = (PC[tonic] + semitones) % 12
    return f"{(MINOR_NAMES if mode == 'minor' else MAJOR_NAMES)[pc]} {mode}"


def uses_flats(key: str | None) -> bool:
    return bool(key) and key in FLAT_KEYS


def transpose_note(note: str, semitones: int, flats: bool) -> str:
    if note not in PC:
        return note
    return (FLATS if flats else SHARPS)[(PC[note] + semitones) % 12]


def transpose_chord(chord: str, semitones: int, flats: bool) -> str:
    """'F#m7/C#' + 1 in a flat key -> 'Gm7/D'. Anything that isn't a chord comes back unchanged."""
    if not chord or chord == "N":
        return chord
    m = _CHORD.match(chord)
    if not m:
        return chord
    root, quality, bass = m.groups()
    out = transpose_note(root, semitones, flats) + quality
    return f"{out}/{transpose_note(bass, semitones, flats)}" if bass else out


def is_chord(text: str) -> bool:
    return bool(_CHORD.match(text.strip()))
