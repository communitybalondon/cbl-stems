"""The chunk + cross-fade maths must give back exactly what the model returns.

A fake "model" that returns its input split into fixed fractions lets us check
that, without downloading any weights.
"""

import numpy as np
import pytest
import torch

from cbl_stems.separate import Cancelled, demix

FRACTIONS = torch.tensor([0.5, 0.3, 0.2])


class SplitModel(torch.nn.Module):
    def forward(self, x):  # (batch, ch, t) -> (batch, stems, ch, t)
        return x[:, None] * FRACTIONS[None, :, None, None].to(x.device)


@pytest.mark.parametrize("length", [1000, 44100 * 3 + 17, 44100 * 10])
@pytest.mark.parametrize("overlap", [1, 2, 4])
def test_overlap_add_is_exact(length, overlap):
    rng = np.random.default_rng(0)
    mix = rng.standard_normal((2, length)).astype(np.float32) * 0.1
    out = demix(SplitModel(), mix, num_stems=3, chunk_size=44100, num_overlap=overlap,
                batch_size=2, device=torch.device("cpu"))
    assert out.shape == (3, 2, length)
    for i, f in enumerate(FRACTIONS.tolist()):
        np.testing.assert_allclose(out[i], mix * f, atol=1e-5)
    np.testing.assert_allclose(out.sum(0), mix, atol=1e-5)


def test_progress_reaches_one_and_cancel_works():
    mix = np.zeros((2, 44100 * 5), dtype=np.float32)
    seen = []
    demix(SplitModel(), mix, num_stems=3, chunk_size=44100, num_overlap=2, batch_size=1,
          device=torch.device("cpu"), progress=seen.append)
    assert seen and seen[-1] == pytest.approx(1.0)
    assert seen == sorted(seen)

    with pytest.raises(Cancelled):
        demix(SplitModel(), mix, num_stems=3, chunk_size=44100, num_overlap=2, batch_size=1,
              device=torch.device("cpu"), should_cancel=lambda: True)
