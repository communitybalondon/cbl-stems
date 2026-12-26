"""Song analysis: beat grid, BPM, time signature and key. Written to analysis.json.

- Beats and downbeats come from Beat This! on the full mix (beats.py).
- BPM is a summary of the beat grid: the median, plus the range if the tempo moves.
- The time signature is the most common number of beats between downbeats, then
  re-read as 6/8 or 12/8 when the rhythm says so (see metre_options).
- Chords: four finders, all on the beat grid: the first untrained one (chords.py), the
  same with the piano and bass notes as evidence, and two trained models (Jiang, BTC;
  chord_engines.py). All are kept under "chord_sets"; "chords" is the one picked for the
  song ("chord_engine", Original + notes unless the user picks another in the song view). The
  cifra and chord strip use "chords".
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


# --- metre: 3/4 or 6/8, 4/4 or 12/8 ------------------------------------------------------
# Beat This! only knows bars of 3 or 4 beats. A 6/8 song usually comes out as "3/4" at a
# fast tempo (it counts the eighth notes; each "bar" is really one dotted-quarter beat).
# We offer every reading that makes sense, pick a default, and the player lets you switch.

def onset_envelopes(mono: np.ndarray, sr: int) -> tuple[np.ndarray, np.ndarray, float]:
    """How much new sound starts at each moment: all frequencies, and bass only (kick, bass)."""
    import librosa

    hop = 220
    env = librosa.onset.onset_strength(y=mono, sr=sr, hop_length=hop)
    low = librosa.onset.onset_strength(y=mono, sr=sr, hop_length=hop, fmax=200, n_mels=32)
    return env, low, sr / hop


def _strength_at(env: np.ndarray, fps: float, t: float, width: float = 0.04) -> float:
    i, k = int(t * fps), max(1, int(width * fps))
    return float(env[max(0, i - k): i + k + 1].max()) if 0 <= i < len(env) else 0.0


def subdivision(env: np.ndarray, fps: float, beats: np.ndarray) -> tuple[float, float]:
    """Average onset strength halfway through each beat, and at its thirds.
    Half > thirds: the beat splits in two (straight). Thirds > half: it splits in three (triplet feel)."""
    half, third = [], []
    for a, b in zip(beats[:-1], beats[1:]):
        d = b - a
        half.append(_strength_at(env, fps, a + d / 2))
        third.append((_strength_at(env, fps, a + d / 3) + _strength_at(env, fps, a + 2 * d / 3)) / 2)
    return (float(np.mean(half)) if half else 0.0), (float(np.mean(third)) if third else 0.0)


def _grid(label: str, beats: np.ndarray, downbeats: np.ndarray, beats_per_bar: int, note: str = "") -> dict:
    tempo = tempo_summary(beats, downbeats) or {}
    tempo.update(time_signature=label, beats_per_bar=beats_per_bar)
    return {
        "label": label,
        "note": note,
        "beats": [round(float(b), 3) for b in beats],
        "downbeats": [round(float(d), 3) for d in downbeats],
        "beat_numbers": beat_numbers(beats, downbeats, beats_per_bar),
        "tempo": tempo,
    }


def metre_options(beats: np.ndarray, downbeats: np.ndarray, beats_per_bar: int, env: np.ndarray,
                  low: np.ndarray, fps: float, chord_starts: list[float]) -> tuple[dict[str, dict], str]:
    """The ways to read this beat grid, and which one is most likely."""
    tempo = tempo_summary(beats, downbeats)
    bpm = tempo["bpm"] if tempo else 0
    half, third = subdivision(env, fps, beats)
    options: dict[str, dict] = {}

    if beats_per_bar == 3:
        options["3/4"] = _grid("3/4", beats, downbeats, 3)
        # 6/8: each "bar" of three is one dotted-quarter beat; two of them make the bar.
        groups = downbeats
        if len(groups) >= 4:
            changes = np.array(chord_starts) if chord_starts else np.array([-99.0])
            strength = np.array([_strength_at(low, fps, t) for t in groups])
            strength = strength / max(float(strength.mean()), 1e-9)
            changed = np.array([float(np.min(np.abs(changes - t)) < 0.08) for t in groups])
            # Bar 1 is where the bass hits harder and the chords tend to change.
            score = [strength[p::2].mean() + changed[p::2].mean() for p in (0, 1)]
            phase = int(np.argmax(score))
            options["6/8"] = _grid("6/8", groups, groups[phase::2], 2,
                                   note=f"dotted-quarter beat; eighth notes at {bpm:g} BPM")
        # The pulse is eighth notes if it's fast, or if nothing splits it in two.
        eighths = bpm >= 160 or (bpm >= 105 and half < 1.15 * third)
        default = "6/8" if eighths and "6/8" in options else "3/4"
    elif beats_per_bar == 4:
        options["4/4"] = _grid("4/4", beats, downbeats, 4)
        if bpm <= 110:  # a dotted-quarter beat faster than that isn't a real 12/8 or 6/8
            options["12/8"] = _grid("12/8", beats, downbeats, 4, note="dotted-quarter beat, triplet feel")
            numbers = beat_numbers(beats, downbeats, 4)
            halves = np.array([b for b, n in zip(beats, numbers) if n in (1, 3)])
            options["6/8"] = _grid("6/8", beats, halves, 2, note="dotted-quarter beat")
        default = "12/8" if "12/8" in options and third > 1.25 * half else "4/4"
    else:
        label = TIME_SIGNATURES.get(beats_per_bar, f"{beats_per_bar}/4")
        options[label] = _grid(label, beats, downbeats, beats_per_bar)
        default = label
    return options, default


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
            progress=lambda f: report(0.05 + 0.5 * f), should_cancel=should_cancel, log=log,
        )
    except Exception as e:  # noqa: BLE001
        if device.type == "cpu" or type(e).__name__ == "Cancelled":
            raise
        # The beat model is small: if the GPU path fails for any reason, the CPU is fine.
        log(f"Finding the beats on the CPU instead ({type(e).__name__} on {device.type})")
        device = devices.pick("cpu")
        beats, downbeats = beat_tracker.track(
            mix, beat_tracker.SAMPLE_RATE, device,
            progress=lambda f: report(0.05 + 0.5 * f), should_cancel=should_cancel, log=log,
        )
    tempo = tempo_summary(beats, downbeats)

    log("Finding the key")
    report(0.58)
    audio, key_source = key_audio(slug)
    key = key_from_profile(chroma_profile(audio))
    key["source"] = key_source
    report(0.6)

    log("Finding the chords")
    numbers = beat_numbers(beats, downbeats, tempo["beats_per_bar"] if tempo else 4)
    from . import chords as chord_finder

    chord_info = chord_finder.detect_for_song(slug, beats, numbers, key["name"], log=log)
    report(0.65)

    log("Working out the time signature")
    env, low, fps = onset_envelopes(mix.mean(axis=0), beat_tracker.SAMPLE_RATE)
    metres, metre = metre_options(
        beats, downbeats, tempo["beats_per_bar"] if tempo else 4, env, low, fps,
        [c["start"] for c in chord_info.get("segments", [])],
    )
    chosen = metres[metre]
    if metre not in ("3/4", "4/4") and chosen["beats"] != [round(float(b), 3) for b in beats]:
        # 6/8 read from "fast 3/4": find the chords again on the real (dotted-quarter)
        # beats and bars, so they change on the beat instead of flickering on eighth notes.
        chord_info = chord_finder.detect_for_song(
            slug, np.array(chosen["beats"]), chosen["beat_numbers"], key["name"], log=log)
    chord_sets = {"v1": {**chord_info, "engine": "v1"}}
    chord_sets.update(note_chords(slug, chosen, key["name"], log))
    report(0.68)
    chord_sets.update(trained_chords(mix.mean(axis=0), chosen, key["name"], device, log, should_cancel,
                                     lambda f: report(0.68 + 0.3 * f)))
    before = library.read_analysis(folder) or {}   # analysed again: the song keeps its chord finder
    engine = chord_engines_default(chord_sets, before.get("chord_engine"))
    report(1.0)

    result = {
        "version": ANALYSIS_VERSION,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "duration": round(duration, 2),
        "device": devices.describe(device),
        "seconds": round(time.perf_counter() - t0, 1),
        # The grid of the most likely time signature (all of them are under "metres").
        "beats": chosen["beats"],
        "downbeats": chosen["downbeats"],
        "beat_numbers": chosen["beat_numbers"],
        "tempo": chosen["tempo"],
        "metre": metre,
        "metres": metres,
        "key": key,
        "chords": chord_sets[engine],
        "chord_engine": engine,
        "chord_sets": chord_sets,
    }
    (folder / "analysis.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    return result


def chord_engines_default(chord_sets: dict, wanted: str | None = None) -> str:
    from .chord_engines import DEFAULT_ENGINE

    for engine in (wanted, DEFAULT_ENGINE, "v1", "jiang", "btc"):
        if engine and engine in chord_sets:
            return engine
    return next(iter(chord_sets))


def note_chords(slug: str, grid: dict, key_name: str | None, log: Callable[[str], None]) -> dict:
    """"Original + notes": the first finder with the piano and bass notes as evidence (the
    notes are found first if needed). Left out, with a log line, if it can't be done."""
    from . import chords as chord_finder

    log("Finding the chords: Original + notes")
    try:
        found = chord_finder.detect_for_song(slug, np.array(grid["beats"]), grid["beat_numbers"], key_name,
                                             log=log, use_notes=True)
    except Exception as e:  # noqa: BLE001
        if type(e).__name__ == "Cancelled":
            raise
        log(f"Couldn't use Original + notes: {e}")
        return {}
    return {"v1notes": {**found, "engine": "v1notes"}}


def trained_chords(mono: np.ndarray, grid: dict, key_name: str | None, device, log: Callable[[str], None],
                   should_cancel: Callable[[], bool] | None, progress: Callable[[float], None]) -> dict:
    """Chords from the trained finders on this beat grid. A finder that fails (e.g. its
    weights can't be downloaded) is left out, with a line in the log, instead of failing
    the whole analysis."""
    from . import chord_engines

    out = {}
    for i, engine in enumerate(chord_engines.TRAINED):
        if should_cancel and should_cancel():
            raise chord_engines.downloads.Cancelled()
        log(f"Finding the chords: {chord_engines.ENGINES[engine]}")
        try:
            out[engine] = chord_engines.find(engine, mono, grid["beats"], grid["beat_numbers"],
                                             grid["tempo"].get("beats_per_bar", 4), key_name, device,
                                             log=log, should_cancel=should_cancel)
        except chord_engines.downloads.Cancelled:
            raise
        except Exception as e:  # noqa: BLE001
            if type(e).__name__ == "Cancelled":
                raise
            log(f"Couldn't use {chord_engines.ENGINES[engine]}: {type(e).__name__}: {e}")
        progress((i + 1) / len(chord_engines.TRAINED))
    return out


def find_chords(slug: str, device_pref: str = "auto", *,
                progress: Callable[[float], None] | None = None,
                should_cancel: Callable[[], bool] | None = None,
                log: Callable[[str], None] = print) -> dict:
    """Find the chords again with the newer finders (Original + notes, Jiang, BTC) on an
    analysed song, its beats, bars and key as they are, keeping the first finder's chords."""
    from . import devices

    folder = library.song_dir(slug)
    current = library.read_analysis(folder)
    if not current or not current.get("beats"):
        raise RuntimeError("Analyse the song first.")
    src = library.source_file(folder)
    report = progress or (lambda f: None)
    device = devices.pick(device_pref)
    log(f"Device: {devices.describe(device)}")
    log("Loading audio")
    mono = audio_io.load(src, KEY_SR, 2).mean(axis=0)
    report(0.05)
    sets = dict(current.get("chord_sets") or {})
    if "v1" not in sets and current.get("chords"):
        sets["v1"] = {**current["chords"], "engine": "v1"}
    grid = {"beats": current["beats"], "beat_numbers": current["beat_numbers"], "tempo": current.get("tempo") or {}}
    key_name = (current.get("key") or {}).get("name")
    sets.update(note_chords(slug, grid, key_name, log))
    report(0.35)
    sets.update(trained_chords(mono, grid, key_name, device, log, should_cancel, lambda f: report(0.35 + 0.6 * f)))
    wanted = current.get("chord_engine") or ("v1" if current.get("chords") else None)   # the song keeps its finder
    current["chord_sets"] = sets
    report(1.0)
    return use_chords(slug, chord_engines_default(sets, wanted), current)


def use_chords(slug: str, engine: str, current: dict | None = None) -> dict:
    """Make one finder's chords the song's chords. The cifra follows unless it was edited
    by hand (then the Rebuild button in the cifra brings the new chords in)."""
    from . import cifra

    folder = library.song_dir(slug)
    current = current or library.read_analysis(folder)
    if not current:
        raise RuntimeError("Analyse the song first.")
    sets = current.get("chord_sets") or {}
    if engine not in sets:
        raise ValueError(f"No chords from '{engine}' for this song yet.")
    current["chord_engine"] = engine
    current["chords"] = sets[engine]
    (folder / "analysis.json").write_text(json.dumps(current, indent=1), encoding="utf-8")
    sheet = cifra.read(slug)
    if sheet and not sheet.get("edited"):
        try:
            cifra.build(slug)
        except RuntimeError:
            pass
    return current


def read(slug: str) -> dict | None:
    return library.read_analysis(library.song_dir(slug))
