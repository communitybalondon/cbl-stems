"""Song analysis: beat grid, BPM, time signature and key. Written to analysis.json.

- Beats and downbeats come from Beat This! on the full mix (beats.py).
- BPM is a summary of the beat grid: the median, plus the range if the tempo moves.
- The time signature is the most common number of beats between downbeats.
- Chords: see chords.py.
- The key is found from the separated stems *without the drums* (a cleaner
  harmonic picture than the full mix), by comparing the song's pitch-class
  profile with major/minor key profiles. If there are no stems yet, the mix is used.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from typing import Callable

import numpy as np

from . import audio_io, library

ANALYSIS_VERSION = 1
KEY_SR = 22050

# Pitch-class profiles (C, C#, D, ... B) for a key whose tonic is C.
PROFILES = {
    # Krumhansl & Kessler (1982), from listening experiments.
    "krumhansl": (
        [6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88],
        [6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17],
    ),
    # Temperley (Kostka-Payne corpus).
    "temperley": (
        [5.0, 2.0, 3.5, 2.0, 4.5, 4.0, 2.0, 4.5, 2.0, 3.5, 1.5, 4.0],
        [5.0, 2.0, 3.5, 4.5, 2.0, 4.0, 2.0, 4.5, 3.5, 2.0, 1.5, 4.0],
    ),
}
DEFAULT_PROFILE = "krumhansl"

# How keys are spelled (the usual choice for each key signature).
MAJOR_NAMES = ["C", "Db", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
MINOR_NAMES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "G#", "A", "Bb", "B"]

TIME_SIGNATURES = {2: "2/4", 3: "3/4", 4: "4/4", 5: "5/4", 6: "6/8", 7: "7/8"}


# --- tempo --------------------------------------------------------------------------
def beat_numbers(beats: np.ndarray, downbeats: np.ndarray, beats_per_bar: int) -> list[int]:
    """1 on each downbeat, counting up in between. Beats before the first downbeat count back from it."""
    numbers = []
    downs = set(np.round(downbeats, 4).tolist())
    count = 0
    first = next((i for i, b in enumerate(beats) if round(float(b), 4) in downs), None)
    for i, b in enumerate(beats):
        if round(float(b), 4) in downs:
            count = 1
        elif first is not None and i < first:
            count = (beats_per_bar - (first - i)) % beats_per_bar + 1
        else:
            count += 1
        numbers.append(int(count))
    return numbers


def tempo_summary(beats: np.ndarray, downbeats: np.ndarray) -> dict | None:
    if len(beats) < 4:
        return None
    ibi = np.diff(beats)
    med = float(np.median(ibi))
    typical = ibi[np.abs(ibi - med) < 0.15 * med]       # ignore odd gaps (pauses, a missed beat)
    bpm = 60.0 / float(typical.mean() if len(typical) else med)
    # Local tempo over 8-beat windows shows whether the song speeds up / slows down.
    win = min(8, len(ibi))
    local = np.array([60.0 / np.mean(ibi[i:i + win]) for i in range(len(ibi) - win + 1)])
    lo, hi = float(np.percentile(local, 5)), float(np.percentile(local, 95))
    steady = (hi - lo) / bpm < 0.04
    counts = []
    idx = np.searchsorted(beats, downbeats - 1e-3)
    for a, b in zip(idx[:-1], idx[1:]):
        counts.append(int(b - a))
    beats_per_bar = int(np.bincount(counts).argmax()) if counts else 4
    if beats_per_bar < 2:
        beats_per_bar = 4
    return {
        "bpm": round(bpm, 1),
        "min_bpm": round(lo, 1),
        "max_bpm": round(hi, 1),
        "steady": bool(steady),
        "beats_per_bar": beats_per_bar,
        "time_signature": TIME_SIGNATURES.get(beats_per_bar, f"{beats_per_bar}/4"),
        "bars_consistent": round(float(np.mean(np.array(counts) == beats_per_bar)), 2) if counts else None,
    }


# --- key ------------------------------------------------------------------------------
def chroma_profile(mono: np.ndarray, sr: int = KEY_SR) -> np.ndarray:
    """How much of each pitch class (C..B) there is over the whole song (sums to 1)."""
    import librosa

    chroma = librosa.feature.chroma_cqt(y=mono.astype(np.float32), sr=sr, hop_length=4096, norm=None)
    profile = chroma.sum(axis=1)
    return profile / max(float(profile.sum()), 1e-12)


def key_from_profile(profile: np.ndarray, profiles: str = DEFAULT_PROFILE) -> dict:
    major, minor = (np.array(p, dtype=float) for p in PROFILES[profiles])
    scores = []
    for tonic in range(12):
        for mode, ref in (("major", major), ("minor", minor)):
            r = float(np.corrcoef(profile, np.roll(ref, tonic))[0, 1])
            names = MAJOR_NAMES if mode == "major" else MINOR_NAMES
            scores.append({"tonic": names[tonic], "mode": mode, "name": f"{names[tonic]} {mode}", "score": round(r, 4)})
    scores.sort(key=lambda s: s["score"], reverse=True)
    best, second = scores[0], scores[1]
    margin = best["score"] - second["score"]
    return {
        "tonic": best["tonic"],
        "mode": best["mode"],
        "name": best["name"],
        "confidence": round(min(1.0, margin / 0.1), 2),   # 0.1 correlation ahead of the next = sure
        "alternative": second["name"],
        "candidates": scores[:4],
        "method": f"chroma + {profiles} profiles",
    }


def key_audio(slug: str) -> tuple[np.ndarray, str]:
    """Mono audio for key detection: the stems without drums if there are any, else the mix."""
    folder = library.song_dir(slug)
    summary = library.song_summary(folder)
    full_runs = [r for r in summary["runs"] if not r["excerpt"]]
    run = next((r for r in full_runs if r["name"] == summary["run"]), full_runs[0] if full_runs else None)
    if run:
        stems = [s for s in run["stems"] if s != "drums"]
        if stems:
            total = None
            for s in stems:
                a = audio_io.load(library.stem_file(slug, run["name"], s), KEY_SR, 2).mean(axis=0)
                total = a if total is None else total[: len(a)] + a[: len(total)]
            return total, f"stems ({run['model_name']}): {', '.join(stems)}"
    src = library.source_file(folder)
    return audio_io.load(src, KEY_SR, 2).mean(axis=0), "full mix"


def essentia_key(mono: np.ndarray, sr: int = KEY_SR, profile: str = "bgate") -> dict:
    """Essentia's key extractor (optional; `uv run --with essentia ...`). For comparison only."""
    import essentia.standard as es  # type: ignore

    audio = mono.astype(np.float32)
    if sr != 44100:
        import soxr

        audio = soxr.resample(audio, sr, 44100).astype(np.float32)
    key, scale, strength = es.KeyExtractor(profileType=profile)(audio)
    return {"name": f"{key} {scale}", "strength": round(float(strength), 3), "method": f"essentia {profile}"}


# --- the whole analysis ------------------------------------------------------------------
def analyse(slug: str, device_pref: str = "auto", *,
            progress: Callable[[float], None] | None = None,
            should_cancel: Callable[[], bool] | None = None,
            log: Callable[[str], None] = print) -> dict:
    from . import beats as beat_tracker
    from . import devices

    t0 = time.perf_counter()
    folder = library.song_dir(slug)
    src = library.source_file(folder)
    if not src:
        raise RuntimeError("This song has no source file.")
    device = devices.pick(device_pref)
    log(f"Device: {devices.describe(device)}")
    report = progress or (lambda f: None)

    log("Loading audio")
    mix = audio_io.load(src, beat_tracker.SAMPLE_RATE, 2)
    duration = mix.shape[-1] / beat_tracker.SAMPLE_RATE
    log("Finding the beats")
    try:
        beats, downbeats = beat_tracker.track(
            mix, beat_tracker.SAMPLE_RATE, device,
            progress=lambda f: report(0.05 + 0.65 * f), should_cancel=should_cancel, log=log,
        )
    except Exception as e:  # noqa: BLE001
        if device.type == "cpu" or type(e).__name__ == "Cancelled":
            raise
        # The beat model is small: if the GPU path fails for any reason, the CPU is fine.
        log(f"Finding the beats on the CPU instead ({type(e).__name__} on {device.type})")
        device = devices.pick("cpu")
        beats, downbeats = beat_tracker.track(
            mix, beat_tracker.SAMPLE_RATE, device,
            progress=lambda f: report(0.05 + 0.65 * f), should_cancel=should_cancel, log=log,
        )
    tempo = tempo_summary(beats, downbeats)

    log("Finding the key")
    report(0.75)
    audio, key_source = key_audio(slug)
    key = key_from_profile(chroma_profile(audio))
    key["source"] = key_source
    report(0.85)

    log("Finding the chords")
    numbers = beat_numbers(beats, downbeats, tempo["beats_per_bar"] if tempo else 4)
    from . import chords as chord_finder

    chord_info = chord_finder.detect_for_song(slug, beats, numbers, key["name"], log=log)
    report(1.0)

    result = {
        "version": ANALYSIS_VERSION,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "duration": round(duration, 2),
        "device": devices.describe(device),
        "seconds": round(time.perf_counter() - t0, 1),
        "beats": [round(float(b), 3) for b in beats],
        "downbeats": [round(float(d), 3) for d in downbeats],
        "beat_numbers": numbers,
        "tempo": tempo,
        "key": key,
        "chords": chord_info,
    }
    (folder / "analysis.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    return result


def read(slug: str) -> dict | None:
    return library.read_analysis(library.song_dir(slug))
