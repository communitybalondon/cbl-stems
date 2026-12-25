"""High-quality key change: Rubber Band's R3 ("Finer") engine, rendered ahead of time.

The live key change in the browser (Signalsmith Stretch) is instant but gets grainy and
wobbly from about -3 semitones. With "High quality" on (Settings, off by default), a key
change also starts a job here that renders the pitched stems with Rubber Band R3, with
formant preservation when "Keep tone" is on (like Elastique's formant mode). When it's
done the player switches to those files, at the same spot; until then you hear the live
version. Speed changes stay live (they sound fine).

Renders are cached per separation and key in <song>/pitched/<run>/<tag>/ (24-bit FLAC);
the newest few are kept. The stems are rendered in parallel (Rubber Band releases the
GIL): measured 9x real time per stereo stem on one core of Claude's workspace.

Rubber Band Library is GPL (v2 or later) via the pylibrb binding: fine for the church's
own use; it may not go into anything sold or closed.
"""

from __future__ import annotations

import json
import os
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

import numpy as np

from . import audio_io, library

KEEP_RENDERS = 3          # per separation
BLOCK = 16384


class Cancelled(Exception):
    pass


def tag(semitones: int, formant: bool) -> str:
    """-3 with formant -> 'm3f'; +2 without -> 'p2'."""
    return f"{'m' if semitones < 0 else 'p'}{abs(int(semitones))}{'f' if formant else ''}"


def render_dir(slug: str, run: str, semitones: int, formant: bool) -> Path:
    return library.song_dir(slug) / "pitched" / library._check_name(run) / tag(semitones, formant)


def wanted_stems(slug: str, run: str, skip: list[str] | None, tracks: list[str] | None = None) -> list[str]:
    """tracks: what the player plays (a split stem's parts in its place); default the run's stems."""
    info = library.run_info(slug, run)
    have = library.every_track(info)
    return [s for s in (tracks or info["stems"]) if s in have and s not in (skip or [])]


def status(slug: str, run: str, semitones: int, formant: bool, skip: list[str] | None = None,
           tracks: list[str] | None = None) -> dict:
    folder = render_dir(slug, run, semitones, formant)
    stems = wanted_stems(slug, run, skip, tracks)
    ready = all((folder / f"{s}.flac").is_file() for s in stems)
    return {"ready": ready, "tag": tag(semitones, formant), "stems": stems}


def shift(audio: np.ndarray, sr: int, semitones: float, formant: bool = True,
          should_cancel: Callable[[], bool] | None = None) -> np.ndarray:
    """audio (channels, samples) -> the same length, pitched, with Rubber Band R3 (offline, studied)."""
    from pylibrb import Option, RubberBandStretcher

    channels, n = audio.shape
    opts = (Option.PROCESS_OFFLINE | Option.ENGINE_FINER | Option.CHANNELS_TOGETHER
            | (Option.FORMANT_PRESERVED if formant else Option.FORMANT_SHIFTED))
    st = RubberBandStretcher(sample_rate=sr, channels=channels, options=opts, initial_time_ratio=1.0,
                             initial_pitch_scale=2 ** (semitones / 12))
    st.set_max_process_size(BLOCK)
    st.set_expected_input_duration(n)
    x = np.ascontiguousarray(audio, dtype=np.float32)
    for i in range(0, n, BLOCK):
        st.study(x[:, i:i + BLOCK], final=i + BLOCK >= n)
    out = []
    for i in range(0, n, BLOCK):
        if should_cancel and should_cancel():
            raise Cancelled()
        st.process(x[:, i:i + BLOCK], final=i + BLOCK >= n)
        out.append(st.retrieve_available())
    y = np.concatenate(out, axis=1) if out else np.zeros((channels, 0), np.float32)
    if y.shape[1] < n:   # offline mode returns the full length; just in case
        y = np.pad(y, ((0, 0), (0, n - y.shape[1])))
    return y[:, :n]


def render(slug: str, run: str, semitones: int, formant: bool, skip: list[str] | None = None,
           tracks: list[str] | None = None, *,
           progress: Callable[[float], None] | None = None,
           should_cancel: Callable[[], bool] | None = None,
           log: Callable[[str], None] = print) -> Path:
    if not semitones:
        raise ValueError("No key change to render.")
    report = progress or (lambda f: None)
    info = library.run_info(slug, run)
    sr = int(info.get("sample_rate") or 44100)
    folder = render_dir(slug, run, semitones, formant)
    stems = wanted_stems(slug, run, skip, tracks)
    todo = [s for s in stems if not (folder / f"{s}.flac").is_file()]
    log(f"High-quality key change ({semitones:+d} semitones{', keep tone' if formant else ''}): "
        f"{', '.join(todo) or 'already done'}")
    folder.mkdir(parents=True, exist_ok=True)
    done = len(stems) - len(todo)
    report(done / max(len(stems), 1))

    def one(stem: str) -> str:
        audio = audio_io.load(library.stem_file(slug, run, stem), sr, 2)
        y = shift(audio, sr, semitones, formant, should_cancel)
        tmp = folder / f"{stem}.part.flac"
        audio_io.write_flac(tmp, y, sr)
        tmp.replace(folder / f"{stem}.flac")
        return stem

    workers = max(1, min(len(todo), os.cpu_count() or 2))
    t0 = time.perf_counter()
    with ThreadPoolExecutor(workers) as ex:
        for stem in ex.map(one, todo):
            done += 1
            report(done / len(stems))
            log(f"  {stem} done")
    (folder / "info.json").write_text(json.dumps({
        "semitones": semitones, "formant": formant, "engine": "Rubber Band R3 (finer)",
        "seconds": round(time.perf_counter() - t0, 1), "created_at": time.time(),
    }), encoding="utf-8")
    _tidy(folder.parent, keep=folder)
    return folder


def _tidy(run_folder: Path, keep: Path) -> None:
    """Keep the newest few renders of this separation (each is ~150 MB)."""
    renders = sorted((p for p in run_folder.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in renders[KEEP_RENDERS:]:
        if old != keep:
            shutil.rmtree(old, ignore_errors=True)
