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


FPS = 100.0


def envelope(hits, length):
    """A fake onset-strength curve with the given (time, strength) hits."""
    env = np.zeros(int(length * FPS) + 10)
    for t, s in hits:
        env[int(t * FPS)] = s
    return env


def test_six_eight_read_from_fast_three_four():
    # Eighth notes at 180 BPM, grouped in threes (what Beat This! gives for a 6/8 song).
    eighth = 60 / 180
    beats = np.arange(48) * eighth
    groups = beats[::3]
    # Bass hits on every other group (bar 1 of 6/8), starting with the SECOND group.
    low = envelope([(t, 3.0 if i % 2 == 1 else 1.0) for i, t in enumerate(groups)], beats[-1] + 1)
    env = envelope([(t, 1.0) for t in beats], beats[-1] + 1)   # nothing between the eighths
    options, default = analysis.metre_options(beats, groups, 3, env, low, FPS, [])
    assert default == "6/8"
    six = options["6/8"]
    assert six["tempo"]["bpm"] == pytest.approx(60, abs=0.5)        # dotted quarter = 180 / 3
    assert six["downbeats"][0] == pytest.approx(groups[1], abs=1e-3)  # bar 1 where the bass is
    assert six["tempo"]["time_signature"] == "6/8"
    assert options["3/4"]["tempo"]["bpm"] == pytest.approx(180, abs=0.5)


def test_waltz_with_eighth_notes_stays_three_four():
    beat = 60 / 120
    beats = np.arange(48) * beat
    hits = [(t, 1.0) for t in beats] + [(t + beat / 2, 0.8) for t in beats]   # straight eighths
    env = envelope(hits, beats[-1] + 1)
    options, default = analysis.metre_options(beats, beats[::3], 3, env, env, FPS, [])
    assert default == "3/4" and "6/8" in options


def test_triplet_feel_four_is_twelve_eight():
    beat = 60 / 70
    beats = np.arange(40) * beat
    hits = [(t, 1.0) for t in beats] + [(t + beat / 3, 0.7) for t in beats] + [(t + 2 * beat / 3, 0.7) for t in beats]
    env = envelope(hits, beats[-1] + 1)
    options, default = analysis.metre_options(beats, beats[::4], 4, env, env, FPS, [])
    assert default == "12/8"
    assert set(options) == {"4/4", "12/8", "6/8"}
