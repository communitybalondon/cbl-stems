"""Beat and downbeat tracking with Beat This! (CPJKU, MIT licence).

The model sees a log-mel spectrogram of the full mix (22 050 Hz mono, 50 frames
per second) and predicts, for every frame, how likely it is to be a beat and a
downbeat. Peaks become beat times. It follows live/drifting tempo, because it
doesn't assume a fixed BPM.

The spectrogram is computed here with plain PyTorch, matching torchaudio's
MelSpectrogram exactly (checked in tests/test_beats.py), so we don't need
torchaudio as a dependency.
"""

from __future__ import annotations

import math
from typing import Callable

import numpy as np
import soxr
import torch
import torch.nn.functional as F

from . import downloads, paths, registry

SAMPLE_RATE = 22050
N_FFT = 1024
HOP = 441              # 22050 / 441 = 50 frames per second
FPS = 50
CHUNK_FRAMES = 1500    # the model was trained on 30 s excerpts
BORDER_FRAMES = 6

CHECKPOINT_NAME = "final0.ckpt"
CHECKPOINT_URL = "https://cloud.cp.jku.at/public.php/dav/files/7ik4RrBKTS273gp/final0.ckpt"
CHECKPOINT_MB = 80


# --- spectrogram (same numbers as beat_this.preprocessing.LogMelSpect) -------------
def _hz_to_mel(freq: float) -> float:
    """Slaney mel scale: linear below 1 kHz, logarithmic above."""
    f_sp = 200.0 / 3
    mels = freq / f_sp
    min_log_hz = 1000.0
    min_log_mel = min_log_hz / f_sp
    logstep = math.log(6.4) / 27.0
    if freq >= min_log_hz:
        mels = min_log_mel + math.log(freq / min_log_hz) / logstep
    return mels


def _mel_to_hz(mels: torch.Tensor) -> torch.Tensor:
    f_sp = 200.0 / 3
    freqs = f_sp * mels
    min_log_hz = 1000.0
    min_log_mel = min_log_hz / f_sp
    logstep = math.log(6.4) / 27.0
    log_t = mels >= min_log_mel
    freqs[log_t] = min_log_hz * torch.exp(logstep * (mels[log_t] - min_log_mel))
    return freqs


def mel_filterbank(n_freqs: int = N_FFT // 2 + 1, f_min: float = 30.0, f_max: float = 11000.0,
                   n_mels: int = 128, sample_rate: int = SAMPLE_RATE) -> torch.Tensor:
    """Triangular mel filters, shape (n_freqs, n_mels), no area normalisation (torchaudio's defaults)."""
    all_freqs = torch.linspace(0, sample_rate // 2, n_freqs)
    m_pts = torch.linspace(_hz_to_mel(f_min), _hz_to_mel(f_max), n_mels + 2)
    f_pts = _mel_to_hz(m_pts)
    f_diff = f_pts[1:] - f_pts[:-1]
    slopes = f_pts.unsqueeze(0) - all_freqs.unsqueeze(1)
    down = -slopes[:, :-2] / f_diff[:-1]
    up = slopes[:, 2:] / f_diff[1:]
    return torch.clamp(torch.min(down, up), min=0)


def log_mel(mono: np.ndarray, device: torch.device) -> torch.Tensor:
    """mono: float audio at 22 050 Hz. Returns (frames, 128)."""
    x = torch.from_numpy(np.ascontiguousarray(mono, dtype=np.float32)).to(device)
    window = torch.hann_window(N_FFT, device=device)
    spec = torch.stft(x, N_FFT, hop_length=HOP, win_length=N_FFT, window=window, center=True,
                      pad_mode="reflect", normalized=True, onesided=True, return_complex=True).abs()
    # normalized=True divides by sqrt(n_fft): torchaudio's normalized="frame_length"
    mel = spec.T @ mel_filterbank().to(device)              # (frames, 128)
    return torch.log1p(1000 * mel)


# --- the model ----------------------------------------------------------------------
def checkpoint_path():
    return paths.models_dir() / "beat-this" / CHECKPOINT_NAME


def ensure_checkpoint(log: Callable[[str], None] = print):
    """Download the Beat This! weights the first time (about 80 MB)."""
    path = checkpoint_path()
    key = f"beat-this/{CHECKPOINT_NAME}"
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        log(f"Downloading the beat tracker (about {CHECKPOINT_MB} MB, only once)")
        downloads.download_url(CHECKPOINT_URL, path)
    # Same trust-on-first-use check as the separation models.
    actual = downloads.sha256_of(path)
    expected = registry.recorded_checksums().get(key)
    if expected and expected != actual:
        raise RuntimeError(f"Checksum mismatch for {path}. Delete it and it will be downloaded again.")
    if not expected:
        registry.record_checksum(key, actual)
    return path


def load_model(device: torch.device, log: Callable[[str], None] = print):
    import inspect

    from .beat_this.model.beat_tracker import BeatThis
    from .beat_this.utils import replace_state_dict_key

    ckpt = torch.load(ensure_checkpoint(log), map_location="cpu", weights_only=True)  # safe mode
    hparams = {k: v for k, v in ckpt["hyper_parameters"].items()
               if k in set(inspect.signature(BeatThis).parameters)}
    model = BeatThis(**hparams)
    model.load_state_dict(replace_state_dict_key(ckpt["state_dict"], "model.", ""))
    return model.to(device).eval()


def _predict(model, spect: torch.Tensor, progress: Callable[[float], None] | None,
             should_cancel: Callable[[], bool] | None) -> tuple[torch.Tensor, torch.Tensor]:
    """Run the model over overlapping 30 s chunks (Beat This!'s split_predict_aggregate, 'keep_first')."""
    n = spect.shape[0]
    step = CHUNK_FRAMES - 2 * BORDER_FRAMES
    starts = list(range(-BORDER_FRAMES, n - BORDER_FRAMES, step))
    if n > step:
        starts[-1] = n - (CHUNK_FRAMES - BORDER_FRAMES)
    beat = torch.full((n,), -1000.0)
    down = torch.full((n,), -1000.0)
    # Reverse order, so earlier chunks overwrite later ones where they overlap.
    for i, start in enumerate(reversed(starts)):
        if should_cancel and should_cancel():
            from .separate import Cancelled
            raise Cancelled()
        a, b = max(start, 0), min(start + CHUNK_FRAMES, n)
        chunk = F.pad(spect[a:b], (0, 0, max(0, -start), max(0, min(BORDER_FRAMES, start + CHUNK_FRAMES - n))))
        out = model(chunk.unsqueeze(0))
        pb = out["beat"][0].float().cpu()[BORDER_FRAMES:-BORDER_FRAMES]
        pd = out["downbeat"][0].float().cpu()[BORDER_FRAMES:-BORDER_FRAMES]
        lo = start + BORDER_FRAMES
        hi = min(lo + len(pb), n)
        if hi > lo:
            beat[lo:hi] = pb[: hi - lo]
            down[lo:hi] = pd[: hi - lo]
        if progress:
            progress((i + 1) / len(starts))
    return beat, down


# --- from frame activations to a clean beat grid ---------------------------------------
# Beat This!'s own "minimal" post-processing takes every strong peak. In busy
# sections (8th-note grooves) the off-beats get strong too, so a few bars come out
# at double speed. A dynamic-programming beat tracker (Ellis 2007) fixes that: it
# picks the chain of peaks that best fits a steady (but slowly drifting) beat period.

def _dominant_period(beat_times: np.ndarray) -> float | None:
    """Most common gap between the model's raw beats, in frames."""
    if len(beat_times) < 8:
        return None
    gaps = np.round(np.diff(beat_times) * FPS).astype(int)
    gaps = gaps[(gaps >= FPS * 60 // 220) & (gaps <= FPS * 60 // 40)]
    if len(gaps) == 0:
        return None
    counts = np.bincount(gaps)
    smooth = counts + np.concatenate([[0], counts[:-1]]) + np.concatenate([counts[1:], [0]])  # merge ±1 frame
    mode = int(smooth.argmax())
    near = gaps[np.abs(gaps - mode) <= max(1, 0.15 * mode)]
    return float(np.median(near))


def dp_beats(act: np.ndarray, period: float, tightness: float = 50.0) -> np.ndarray:
    """Best chain of beat frames: high activation, gaps close to `period`. Returns frame indices."""
    n = len(act)
    score = act.astype(float).copy()
    back = np.full(n, -1)
    lo_gap, hi_gap = max(1, int(round(period / 2))), int(round(period * 2))
    for t in range(lo_gap, n):
        a, b = max(0, t - hi_gap), t - lo_gap + 1
        prev = np.arange(a, b)
        cand = score[prev] - tightness * np.log((t - prev) / period) ** 2
        j = int(cand.argmax())
        if cand[j] > 0:
            score[t] += cand[j]
            back[t] = prev[j]
    # Start from the best frame near the end and follow the chain back.
    tail = max(0, n - int(round(period)))
    t = tail + int(score[tail:].argmax())
    frames = []
    while t >= 0:
        frames.append(t)
        t = back[t]
    frames = np.array(frames[::-1])
    # No beats in silence at the very start/end (count-ins and tails stay if they have beats).
    strong = np.nonzero(act[frames] > 0.3)[0]
    if len(strong):
        frames = frames[strong[0]: strong[-1] + 1]
    return frames


def bar_positions(down_prob: np.ndarray, beats_per_bar: int, irregular: float = 0.02) -> tuple[np.ndarray, float]:
    """Viterbi over 'which beat of the bar is this'. Bars normally have beats_per_bar beats,
    but a bar may end early now and then (a 2-beat bar in a worship song)."""
    n, k = len(down_prob), beats_per_bar
    p = np.clip(down_prob, 1e-4, 1 - 1e-4)
    emit = np.where(np.arange(k)[None, :] == 0, np.log(p)[:, None], np.log(1 - p)[:, None])
    stay, jump = np.log(1 - irregular), np.log(irregular)
    delta = emit[0] + np.log(1.0 / k)
    back = np.zeros((n, k), dtype=int)
    for i in range(1, n):
        new = np.full(k, -np.inf)
        for s in range(k):
            # normal step: previous position s-1 (wrapping to 0 after the last beat)
            prev = (s - 1) % k
            best, arg = delta[prev] + stay, prev
            if s == 0:  # or a bar that ends early: any position -> 1
                alt = delta + jump
                alt[k - 1] = -np.inf  # (that's the normal step)
                j = int(alt.argmax())
                if alt[j] > best:
                    best, arg = alt[j], j
            new[s], back[i, s] = best, arg
        delta = new + emit[i]
    path = np.zeros(n, dtype=int)
    path[-1] = int(delta.argmax())
    for i in range(n - 1, 0, -1):
        path[i - 1] = back[i, path[i]]
    return path, float(delta.max())


def clean_grid(beat_logits: torch.Tensor, down_logits: torch.Tensor,
               raw_beats: np.ndarray, raw_downbeats: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    act = torch.sigmoid(beat_logits).numpy()
    dact = torch.sigmoid(down_logits).numpy()
    period = _dominant_period(raw_beats)
    if period is None:
        return raw_beats, raw_downbeats
    frames = dp_beats(act, period)
    if len(frames) < 4:
        return raw_beats, raw_downbeats
    # Double-time check: if every other beat is clearly weaker, those are off-beats
    # (an 8th-note groove), so the real beat is twice as long.
    strength = act[frames]
    even, odd = strength[0::2].mean(), strength[1::2].mean()
    if min(even, odd) < 0.8 * max(even, odd) and 60 * FPS / (2 * period) >= 55:
        period *= 2
        frames = dp_beats(act, period)
    # downbeat probability at each beat (allow ±2 frames)
    dp = np.array([dact[max(0, f - 2): f + 3].max() for f in frames])
    best = None
    for k in (3, 4):
        path, ll = bar_positions(dp, k)
        if best is None or ll > best[1]:
            best = (path, ll)
    path = best[0]
    beats_t = _refine(beat_logits.numpy(), frames) / FPS
    return beats_t, beats_t[path == 0]


def _refine(logits: np.ndarray, frames: np.ndarray) -> np.ndarray:
    """Sub-frame beat positions (frames are 20 ms apart): fit a parabola through each peak."""
    out = frames.astype(float)
    for i, f in enumerate(frames):
        if 0 < f < len(logits) - 1:
            a, b, c = logits[f - 1], logits[f], logits[f + 1]
            den = a - 2 * b + c
            if den < 0:  # a real peak
                out[i] = f + float(np.clip(0.5 * (a - c) / den, -0.5, 0.5))
    return out


def track(mix: np.ndarray, sample_rate: int, device: torch.device, *,
          progress: Callable[[float], None] | None = None,
          should_cancel: Callable[[], bool] | None = None,
          log: Callable[[str], None] = print) -> tuple[np.ndarray, np.ndarray]:
    """mix: (channels, samples). Returns (beat times, downbeat times) in seconds."""
    from .beat_this.model.postprocessor import Postprocessor

    mono = mix.mean(axis=0) if mix.ndim == 2 else mix
    if sample_rate != SAMPLE_RATE:
        mono = soxr.resample(mono, sample_rate, SAMPLE_RATE)
    model = load_model(device, log)
    with torch.inference_mode():
        spect = log_mel(mono, device)
        beat, down = _predict(model, spect, progress, should_cancel)
    raw_beats, raw_downbeats = Postprocessor(type="minimal", fps=FPS)(beat, down)
    return clean_grid(beat, down, np.asarray(raw_beats, dtype=float), np.asarray(raw_downbeats, dtype=float))
