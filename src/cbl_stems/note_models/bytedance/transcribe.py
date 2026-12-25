"""Audio in, piano notes out."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

import numpy as np
import torch

from .model import FRAMES_PER_SECOND, KEYS, SAMPLE_RATE, NoteModel

SEGMENT = 10 * SAMPLE_RATE       # the model listens to 10 s at a time, in steps of 5 s
ONSET, OFFSET, FRAME = 0.3, 0.3, 0.1      # the original's thresholds
LOWEST_KEY = 21


def load(checkpoint: Path, device) -> NoteModel:
    weights = torch.load(checkpoint, map_location="cpu", weights_only=True)["model"]["note_model"]
    model = NoteModel()
    model.load_state_dict(weights)        # strict: every weight must be there
    return model.to(device).eval()


def outputs(model: NoteModel, audio: np.ndarray, device, progress: Callable[[float], None] | None = None,
            should_stop: Callable[[], None] | None = None) -> list[np.ndarray]:
    """The model's four outputs for the whole of `audio` (mono, 16 kHz), as (frames, 88) arrays."""
    pad = -len(audio) % SEGMENT
    audio = np.concatenate([audio, np.zeros(pad, np.float32)]).astype(np.float32)
    starts = range(0, len(audio) - SEGMENT + 1, SEGMENT // 2)
    found = []
    with torch.inference_mode():
        for k, a in enumerate(starts):
            if should_stop:
                should_stop()
            out = model(torch.from_numpy(audio[a:a + SEGMENT])[None].to(device))
            found.append([o[0].float().cpu().numpy() for o in out])
            if progress:
                progress((k + 1) / len(starts))
    return [_join([f[i] for f in found]) for i in range(4)]


def _join(parts: list[np.ndarray]) -> np.ndarray:
    """Use the middle half of each 10 s stretch (and the outer quarters at the two ends)."""
    if len(parts) == 1:
        return parts[0]
    parts = [p[:-1] for p in parts]                    # one extra frame from the centred STFT
    n = len(parts[0])
    a, b = n // 4, n * 3 // 4
    return np.concatenate([parts[0][:b], *(p[a:b] for p in parts[1:-1]), parts[-1][a:]])


def peaks(x: np.ndarray, threshold: float, neighbour: int) -> tuple[np.ndarray, np.ndarray]:
    """Where each key's curve has a peak over `threshold` that falls away for `neighbour` frames on
    both sides, and how far between two frames the top really is (-0.5..0.5)."""
    n = len(x)
    peak = np.zeros(x.shape, bool)
    shift = np.zeros(x.shape, np.float32)
    if n <= 2 * neighbour:
        return peak, shift
    mid = slice(neighbour, n - neighbour)
    ok = x[mid] > threshold
    for i in range(neighbour):
        ok &= x[neighbour - i:n - neighbour - i] >= x[neighbour - i - 1:n - neighbour - i - 1]
        ok &= x[neighbour + i:n - neighbour + i] >= x[neighbour + i + 1:n - neighbour + i + 1]
    peak[mid] = ok
    t, k = np.nonzero(peak)
    before, here, after = x[t - 1, k], x[t, k], x[t + 1, k]
    with np.errstate(divide="ignore", invalid="ignore"):
        s = (after - before) / (here - np.minimum(before, after)) / 2
    shift[t, k] = np.nan_to_num(s, nan=0.0, posinf=0.0, neginf=0.0)     # (a flat top)
    return peak, shift


def notes_from(onset, offset, frame, velocity) -> list[list[float]]:
    """The four outputs -> [[start, end, pitch, velocity 0..1], ...], sorted by start."""
    on, on_shift = peaks(onset, ONSET, 2)
    off, off_shift = peaks(offset, OFFSET, 4)
    out = []
    for key in range(KEYS):
        starts = np.nonzero(on[:, key])[0]
        if not len(starts):
            continue
        ends = np.nonzero(off[:, key])[0]
        silent = np.nonzero(frame[:, key] <= FRAME)[0]
        last = len(on) - 1
        for j, a in enumerate(starts):
            if a == 0:
                continue
            nxt = starts[j + 1] if j + 1 < len(starts) else None
            i = np.searchsorted(silent, a + 1)
            gone = silent[i] if i < len(silent) else None               # the note has died away
            limit = min(a + 600, last)                                   # 6 s at most
            until = min(gone if gone is not None else limit, limit)
            if nxt is not None and nxt <= until:                         # struck again before it ended
                end, end_shift = nxt - 1, 0.0
            elif gone is not None and gone <= limit:
                i = np.searchsorted(ends, a + 1)
                let_go = ends[i] if i < len(ends) and ends[i] <= gone else None
                end = let_go if let_go is not None and let_go - a > gone - let_go else gone
                end_shift = off_shift[end, key]
            else:
                end, end_shift = limit, off_shift[limit, key]
            start = (a + on_shift[a, key]) / FRAMES_PER_SECOND
            stop = (end + end_shift) / FRAMES_PER_SECOND
            out.append([float(start), float(stop), key + LOWEST_KEY, float(velocity[a, key])])
    return sorted(out, key=lambda n: (n[0], n[2]))
