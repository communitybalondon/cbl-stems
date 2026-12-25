"""Split a song into stems.

How it works: the song is cut into overlapping chunks (about 10-15 s each). Each
chunk goes through the model, and the results are cross-faded back together
(overlap-add). This keeps memory use fixed, whatever the length of the song.
The overlap-add method follows ZFTurbo's reference code (MIT licence).
"""

from __future__ import annotations

import contextlib
import json
import platform
import shutil
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import numpy as np
import torch
import torch.nn.functional as F

from . import __version__, audio_io, devices, library, msst_bridge
from .library import slugify  # noqa: F401  (kept here for older imports)
from .registry import ModelEntry

ProgressFn = Callable[[float], None]      # receives 0.0 .. 1.0
CancelFn = Callable[[], bool]             # return True to stop

MIN_CHUNK_SECONDS = 3.0


class Cancelled(Exception):
    pass


# --- the core: chunked inference --------------------------------------------
def _fade_window(size: int, fade: int) -> torch.Tensor:
    w = torch.ones(size)
    if fade > 0:
        w[:fade] = torch.linspace(0, 1, fade)
        w[-fade:] = torch.linspace(1, 0, fade)
    return w


def demix(
    model: torch.nn.Module,
    mix: np.ndarray,
    *,
    num_stems: int,
    chunk_size: int,
    num_overlap: int,
    batch_size: int,
    device: torch.device,
    amp_dtype: torch.dtype | None = None,
    progress: ProgressFn | None = None,
    should_cancel: CancelFn | None = None,
) -> np.ndarray:
    """Run `model` over `mix` (channels, samples). Returns (stems, channels, samples).

    Accumulation happens on the CPU in float32, so only one batch of chunks is
    ever on the GPU.
    """
    x = torch.from_numpy(mix).float()
    length = x.shape[-1]
    step = max(1, chunk_size // num_overlap)
    border = chunk_size - step
    # No overlap means nothing to cross-fade with (a fade would leave gaps).
    fade = chunk_size // 10 if step < chunk_size else 0
    window = _fade_window(chunk_size, fade)

    # Mirror-pad the ends so the first/last chunks have context.
    padded = length > 2 * border and border > 0
    if padded:
        x = F.pad(x[None], (border, border), mode="reflect")[0]
    total = x.shape[-1]

    result = torch.zeros((num_stems,) + tuple(x.shape), dtype=torch.float32)
    counter = torch.zeros(total, dtype=torch.float32)

    starts = list(range(0, total, step))
    batch, where = [], []
    use_amp = amp_dtype is not None

    amp_ctx = torch.autocast(device_type=device.type, dtype=amp_dtype) if use_amp else contextlib.nullcontext()
    with torch.inference_mode(), amp_ctx:
        for n, start in enumerate(starts):
            if should_cancel and should_cancel():
                raise Cancelled()
            part = x[:, start:start + chunk_size]
            seg = part.shape[-1]
            pad_mode = "reflect" if seg > chunk_size // 2 else "constant"
            if seg < chunk_size:
                part = F.pad(part[None], (0, chunk_size - seg), mode=pad_mode)[0]
            batch.append(part)
            where.append((start, seg))

            if len(batch) >= batch_size or n == len(starts) - 1:
                out = model(torch.stack(batch).to(device))
                out = out.float().cpu()
                if out.ndim == 3:  # single-stem models return (batch, channels, samples)
                    out = out.unsqueeze(1)
                for j, (s, seg_len) in enumerate(where):
                    w = window.clone()
                    if s == 0:
                        w[:fade] = 1
                    if s + step >= total:
                        w[-fade:] = 1
                    result[..., s:s + seg_len] += out[j, ..., :seg_len] * w[:seg_len]
                    counter[s:s + seg_len] += w[:seg_len]
                batch.clear()
                where.clear()
                if progress:
                    progress((n + 1) / len(starts))

    result = (result / counter.clamp_min(1e-8)).nan_to_num_(0.0)
    if padded:
        result = result[..., border:-border]
    return result.numpy()


def demix_with_retry(model, mix: np.ndarray, *, chunk_size: int, num_overlap: int, batch_size: int, sample_rate: int,
                     device: torch.device, amp_dtype=None, log: Callable[[str], None] = print,
                     **kwargs) -> tuple[np.ndarray, int]:
    """demix(), and if memory runs out again with smaller pieces. Returns (stems, chunk size used)."""
    while True:
        try:
            log(f"Chunk {chunk_size / sample_rate:.1f} s, overlap x{num_overlap}, batch {batch_size}"
                + (", float16" if amp_dtype else ""))
            return demix(model, mix, chunk_size=chunk_size, num_overlap=num_overlap, batch_size=batch_size,
                         device=device, amp_dtype=amp_dtype, **kwargs), chunk_size
        except Exception as e:  # noqa: BLE001
            if not _is_oom(e):
                raise
            _free_memory(device)
            if batch_size > 1:
                batch_size = 1
            elif chunk_size // 2 >= MIN_CHUNK_SECONDS * sample_rate:
                chunk_size //= 2
            else:
                raise RuntimeError(
                    "Ran out of memory even with small chunks. Close other apps, or try --device cpu."
                ) from e
            log("Out of memory, retrying with smaller pieces...")


def _is_oom(e: BaseException) -> bool:
    if isinstance(e, getattr(torch, "OutOfMemoryError", ())):
        return True
    msg = str(e).lower()
    return "out of memory" in msg or "mps backend out of memory" in msg


def _free_memory(device: torch.device) -> None:
    import gc

    gc.collect()
    if device.type == "cuda":
        torch.cuda.empty_cache()
    elif device.type == "mps":
        torch.mps.empty_cache()


# --- a full job: file in, stems out -----------------------------------------
@dataclass
class RunReport:
    model_id: str
    model_name: str
    architecture: str
    stems: list[str]
    device: str
    device_name: str
    input_file: str
    audio_seconds: float
    load_seconds: float
    separate_seconds: float
    realtime_factor: float          # audio seconds processed per second of work
    chunk_seconds: float
    num_overlap: int
    gain_db: float                  # gain applied to all stems to avoid clipping (0 = none)
    residual_db: float              # (mix - sum of stems) vs mix: lower is better
    sample_rate: int
    app_version: str = __version__
    msst_version: str = field(default_factory=msst_bridge.msst_version)
    torch_version: str = torch.__version__
    platform: str = field(default_factory=platform.platform)
    finished_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))


def default_song_folder(input_file: Path) -> Path:
    return library.library_dir() / slugify(input_file.stem)


def amp_dtype_for(device: torch.device, config) -> torch.dtype | None:
    """Mixed precision only on NVIDIA GPUs (faster, less memory). Apple GPU and CPU stay float32."""
    use_amp = bool(getattr(config.training, "use_amp", True))
    if device.type == "cuda" and use_amp:
        return torch.float16
    return None


def separate_file(
    input_file: Path,
    model_entry: ModelEntry,
    *,
    device_pref: str = "auto",
    song_folder: Path | None = None,
    chunk_seconds: float | None = None,
    num_overlap: int | None = None,
    start: float = 0.0,
    duration: float | None = None,
    keep_stems: list[str] | None = None,
    progress: ProgressFn | None = None,
    should_cancel: CancelFn | None = None,
    log: Callable[[str], None] = print,
) -> RunReport:
    """Separate one file. `keep_stems` limits which stem files are written (default: all)."""
    if not model_entry.is_installed():
        raise RuntimeError(f"Model '{model_entry.id}' isn't downloaded yet. Run: cbl-stems download {model_entry.id}")

    device = devices.pick(device_pref)
    log(f"Device: {devices.describe(device)}")

    t0 = time.perf_counter()
    model, config = msst_bridge.build_model(
        model_entry.architecture, model_entry.config_path(), model_entry.checkpoint_path(),
        trusted_pickle=model_entry.trusted_pickle,
    )
    model.to(device)
    sr = int(getattr(config.audio, "sample_rate", 44100))
    channels = int(getattr(config.audio, "num_channels", 2))
    stems = list(config.training.instruments)
    if getattr(config.training, "target_instrument", None):
        stems = [config.training.target_instrument]

    mix = audio_io.load(input_file, sr, channels, start=start, duration=duration)
    load_seconds = time.perf_counter() - t0
    audio_seconds = mix.shape[-1] / sr
    log(f"Model: {model_entry.name}  |  stems: {', '.join(stems)}  |  audio: {audio_seconds:.1f} s")

    # Some models expect a normalised input (mean 0, std 1); undo it afterwards.
    normalize = bool(getattr(config.inference, "normalize", False))
    if normalize:
        mono = mix.mean(0)
        mean, std = float(mono.mean()), float(mono.std()) or 1.0
        model_in = (mix - mean) / std
    else:
        model_in = mix

    inf = config.inference
    chunk_size = int(chunk_seconds * sr) if chunk_seconds else int(getattr(inf, "chunk_size", None) or config.audio.chunk_size)
    overlap = int(num_overlap or getattr(inf, "num_overlap", 2))
    batch_size = int(getattr(inf, "batch_size", 1))
    if device.type == "cpu":
        batch_size = 1  # batching doesn't speed up the CPU, and big batches can run it out of memory
    amp = amp_dtype_for(device, config)

    t1 = time.perf_counter()
    out, chunk_size = demix_with_retry(
        model, model_in, num_stems=len(stems), chunk_size=chunk_size, num_overlap=overlap, batch_size=batch_size,
        sample_rate=sr, device=device, amp_dtype=amp, progress=progress, should_cancel=should_cancel, log=log)
    separate_seconds = time.perf_counter() - t1

    if normalize:
        out = out * std + mean

    # Quality check: the stems should add back up to the original.
    residual = mix - out.sum(axis=0)
    residual_db = float(10 * np.log10((residual ** 2).mean() / max((mix ** 2).mean(), 1e-12) + 1e-12))

    # Avoid clipping in the 24-bit files: if any stem peaks over 0 dBFS, turn all of
    # them down by the same amount (recorded in run.json so the mixer can undo it).
    peak = float(np.abs(out).max())
    gain = 1.0 if peak <= 0.999 else 0.999 / peak
    gain_db = float(20 * np.log10(gain))

    song_folder = song_folder or default_song_folder(input_file)
    # A test on part of the song must never overwrite the full-song stems.
    run_name = model_entry.id
    if start or duration:
        run_name += f"__excerpt-{start:g}s-{audio_seconds:.0f}s"
    out_dir = song_folder / "stems" / run_name
    out_dir.mkdir(parents=True, exist_ok=True)
    source_copy = song_folder / f"source{input_file.suffix.lower()}"
    if not source_copy.exists():
        shutil.copy2(input_file, source_copy)
    written = [name for name in stems if not keep_stems or name in keep_stems]
    from . import split

    split.forget(out_dir)   # parts split from the stems being replaced
    for name, audio in zip(stems, out):
        if name in written:
            audio_io.write_flac(out_dir / f"{name}.flac", audio * gain, sr)
        else:
            (out_dir / f"{name}.flac").unlink(missing_ok=True)  # left over from an earlier run

    report = RunReport(
        model_id=model_entry.id, model_name=model_entry.name, architecture=model_entry.architecture,
        stems=written, device=device.type, device_name=devices.describe(device), input_file=str(input_file),
        audio_seconds=round(audio_seconds, 2), load_seconds=round(load_seconds, 2),
        separate_seconds=round(separate_seconds, 2),
        realtime_factor=round(audio_seconds / max(separate_seconds, 1e-6), 3),
        chunk_seconds=round(chunk_size / sr, 2), num_overlap=overlap,
        gain_db=round(gain_db, 2), residual_db=round(residual_db, 1), sample_rate=sr,
    )
    (out_dir / "run.json").write_text(json.dumps(asdict(report), indent=2), encoding="utf-8")
    log(f"Wrote {len(written)} stems to {out_dir}")
    return report
