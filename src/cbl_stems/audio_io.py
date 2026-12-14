"""Read any audio file into a float32 (channels, samples) array, and write FLAC stems."""

from __future__ import annotations

import io
import subprocess
from pathlib import Path

import numpy as np
import soundfile as sf
import soxr

from . import paths


def _read_with_ffmpeg(path: Path) -> tuple[np.ndarray, int]:
    ffmpeg = paths.ffmpeg()
    if not ffmpeg:
        raise RuntimeError(
            f"Can't read {path.name} directly. Install ffmpeg to open this format "
            "(Mac: `brew install ffmpeg`, Windows: `winget install ffmpeg`), or convert it to WAV/FLAC."
        )
    out = subprocess.run(
        [ffmpeg, "-v", "error", "-i", str(path), "-vn", "-f", "wav", "-acodec", "pcm_f32le", "-"],
        capture_output=True, **paths.no_window(),
    )
    if out.returncode != 0:
        raise RuntimeError(f"ffmpeg couldn't read {path.name}: {out.stderr.decode(errors='replace')[:500]}")
    data, sr = sf.read(io.BytesIO(out.stdout), dtype="float32", always_2d=True)
    return data, sr


def load(path: Path, target_sr: int, channels: int = 2,
         start: float = 0.0, duration: float | None = None) -> np.ndarray:
    """Return float32 audio shaped (channels, samples) at target_sr."""
    try:
        data, sr = sf.read(str(path), dtype="float32", always_2d=True)  # WAV, FLAC, AIFF, OGG, MP3
    except Exception:
        data, sr = _read_with_ffmpeg(path)  # M4A/AAC, video files, ...

    if start or duration:
        a = int(start * sr)
        b = a + int(duration * sr) if duration else None
        data = data[a:b]
    if data.shape[0] == 0:
        raise RuntimeError(f"{path.name}: no audio in the chosen range.")

    if sr != target_sr:
        data = soxr.resample(data, sr, target_sr, quality="VHQ")

    if data.shape[1] == 1 and channels == 2:
        data = np.repeat(data, 2, axis=1)
    elif data.shape[1] > channels:
        data = data[:, :channels]
    return np.ascontiguousarray(data.T, dtype=np.float32)


def write_flac(path: Path, audio: np.ndarray, sr: int) -> None:
    """audio is (channels, samples) float in [-1, 1]. Written as 24-bit FLAC."""
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), np.clip(audio.T, -1.0, 1.0), sr, format="FLAC", subtype="PCM_24")
