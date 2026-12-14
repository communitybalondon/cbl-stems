"""Our spectrogram must match Beat This!'s (torchaudio's) exactly, or the model sees the wrong input.

The reference numbers below were computed with beat_this.preprocessing.LogMelSpect
(torchaudio 2.11) for the same test signal.
"""

import numpy as np
import torch

from cbl_stems import beats


def test_signal():
    rng = np.random.default_rng(0)
    x = rng.standard_normal(22050 * 7).astype(np.float32) * 0.1
    t = np.arange(22050 * 7) / 22050
    return x + 0.3 * np.sin(2 * np.pi * (100 + 200 * t) * t).astype(np.float32)


def test_log_mel_matches_torchaudio_reference():
    spect = beats.log_mel(test_signal(), torch.device("cpu"))
    assert spect.shape == (351, 128)
    got = [float(v) for v in spect[[0, 10, 100, 349], [0, 5, 60, 127]]]
    np.testing.assert_allclose(got, [7.2452, 7.7406, 4.5778, 6.6373], atol=2e-3)
    assert abs(float(spect.mean()) - 5.0418) < 2e-3
    assert abs(float(spect.std()) - 0.969) < 2e-3


def test_model_runs_on_long_input_and_peaks_become_times():
    """An untrained model (no download needed) through our chunking: shapes and timing only."""
    from cbl_stems.beat_this.model.beat_tracker import BeatThis
    from cbl_stems.beat_this.model.postprocessor import Postprocessor

    torch.manual_seed(0)
    model = BeatThis(n_layers=1).eval()
    spect = torch.randn(1600, 128)  # longer than one 30 s chunk
    seen = []
    with torch.inference_mode():
        beat, down = beats._predict(model, spect, seen.append, None)
    assert beat.shape == (1600,) and down.shape == (1600,)
    assert (beat > -1000).all()            # every frame got a prediction
    assert seen[-1] == 1.0

    # A clean activation: a peak every 25 frames (0.5 s = 120 BPM), downbeat every 4th.
    act = torch.full((500,), -10.0)
    act[::25] = 10.0
    dact = torch.full((500,), -10.0)
    dact[::100] = 10.0
    b, d = Postprocessor(type="minimal", fps=beats.FPS)(act, dact)
    np.testing.assert_allclose(b[:4], [0.0, 0.5, 1.0, 1.5])
    np.testing.assert_allclose(d[:3], [0.0, 2.0, 4.0])


def test_grid_cleanup_ignores_strong_off_beats():
    """A busy section where off-beats look like beats must not come out at double speed."""
    n = 3000
    logits = torch.full((n,), -8.0)
    logits[10::30] = 8.0                       # the beat: every 30 frames (100 BPM)
    logits[1225:1800:30] = 1.5                 # strong off-beats in the middle section
    down = torch.full((n,), -8.0)
    down[10::120] = 8.0                        # 4/4
    raw = np.sort(np.concatenate([np.arange(10, n, 30), np.arange(1225, 1800, 30)])) / beats.FPS
    b, d = beats.clean_grid(logits, down, raw, raw[::4])
    gaps = np.diff(b)
    assert np.allclose(gaps, 0.6, atol=0.02)
    np.testing.assert_allclose(d[:3], [0.2, 2.6, 5.0], atol=0.02)
