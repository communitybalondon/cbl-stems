import numpy as np
import pytest

from cbl_stems import analysis


def grid(bpm, n, per_bar=4, start=0.3, pickup=0):
    beats = start + np.arange(n) * 60 / bpm
    downbeats = beats[pickup::per_bar]
    return beats, downbeats


def test_steady_tempo_and_time_signature():
    b, d = grid(72, 200)
    t = analysis.tempo_summary(b, d)
    assert t["bpm"] == pytest.approx(72, abs=0.1)
    assert t["steady"] and t["time_signature"] == "4/4" and t["beats_per_bar"] == 4


def test_three_four_and_drifting_tempo():
    ibi = np.linspace(60 / 70, 60 / 78, 150)   # speeds up from 70 to 78 BPM
    b = np.concatenate([[0], np.cumsum(ibi)])
    d = b[::3]
    t = analysis.tempo_summary(b, d)
    assert t["time_signature"] == "3/4"
    assert not t["steady"]
    assert 69 < t["min_bpm"] < 72 and 76 < t["max_bpm"] < 79


def test_beat_numbers_with_pickup():
    b, d = grid(100, 10, pickup=2)
    assert analysis.beat_numbers(b, d, 4) == [3, 4, 1, 2, 3, 4, 1, 2, 3, 4]


def tones(freqs, seconds=4.0, sr=22050):
    t = np.arange(int(sr * seconds)) / sr
    return sum(np.sin(2 * np.pi * f * t) for f in freqs).astype(np.float32) / len(freqs)


def midi(n):
    return 440 * 2 ** ((n - 69) / 12)


@pytest.mark.parametrize("tonic,mode,name", [(67, "major", "G major"), (64, "minor", "E minor")])
def test_key_of_a_chord_progression(tonic, mode, name):
    # I - IV - V - I (major) or i - iv - V - i (minor), with the tonic in the bass
    third = 4 if mode == "major" else 3
    sub_third = 4 if mode == "major" else 3
    chords = [
        [tonic - 12, tonic, tonic + third, tonic + 7],
        [tonic - 7, tonic + 5, tonic + 5 + sub_third, tonic + 12],
        [tonic - 5, tonic + 7, tonic + 11, tonic + 14],
        [tonic - 12, tonic, tonic + third, tonic + 7],
    ]
    audio = np.concatenate([tones([midi(n) for n in c], 2.0) for c in chords])
    key = analysis.key_from_profile(analysis.chroma_profile(audio))
    assert key["name"] == name
    assert key["candidates"][0]["name"] == name
