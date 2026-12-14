import numpy as np

from cbl_stems import chords

SR = 22050


def midi(n):
    return 440 * 2 ** ((n - 69) / 12)


def tone(notes, seconds):
    t = np.arange(int(SR * seconds)) / SR
    return sum(np.sin(2 * np.pi * midi(n) * t) for n in notes) / len(notes)


def song(progression, beats_per_chord=4, bpm=90):
    """progression: [(chord notes, bass note)] -> harmony audio, bass audio, beats."""
    beat = 60 / bpm
    harm = np.concatenate([tone(c, beat * beats_per_chord) for c, _ in progression]).astype(np.float32)
    bass = np.concatenate([tone([b], beat * beats_per_chord) for _, b in progression]).astype(np.float32)
    beats = np.arange(len(progression) * beats_per_chord) * beat
    numbers = [i % 4 + 1 for i in range(len(beats))]
    return harm + 0.5 * bass, bass, beats, numbers


def test_four_chord_song_in_g_with_a_slash_chord():
    G, D, Em, C = [67, 71, 74], [62, 66, 69], [64, 67, 71], [60, 64, 67]
    prog = [(G, 43), (D, 38), (Em, 40), (C, 36), (G, 47)]   # last one: G with B in the bass
    harm, bass, beats, numbers = song(prog)
    segs = chords.detect(harm, bass, beats, numbers, "G major")
    assert [s["chord"] for s in segs] == ["G", "D", "Em", "C", "G/B"]
    assert segs[1]["start"] == round(beats[4], 3)


def test_flat_keys_are_spelled_with_flats():
    Bb, Eb, F = [70, 74, 77], [63, 67, 70], [65, 69, 72]
    harm, bass, beats, numbers = song([(Bb, 46), (Eb, 39), (F, 41)])
    assert [s["chord"] for s in chords.detect(harm, bass, beats, numbers, "Bb major")] == ["Bb", "Eb", "F"]
