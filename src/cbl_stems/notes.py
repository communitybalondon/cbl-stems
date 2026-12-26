"""Note detection per stem (for the piano roll), and MIDI export.

Basic Pitch (Spotify) listens to a separated stem and finds its notes. Each kind of
stem gets its own settings: bass and vocals are cleaned up to one note at a time
(that's how they're played/sung, and it makes lines much easier to read); piano,
guitar and other keep chords.

Saved as notes/<stem>.json:  {"stem", "method", "notes": [[start, end, midi pitch, velocity 0..1], ...]}
"""

from __future__ import annotations

import io
import json
from datetime import datetime, timezone
from typing import Callable

import numpy as np

from . import audio_io, library

# Per-stem settings. Frequencies in Hz; thresholds as in Basic Pitch (0..1); min note length in ms.
SETTINGS = {
    "vocals": dict(min_freq=75, max_freq=1100, onset=0.5, frame=0.3, min_ms=100, mono=True, legato=True),
    "bass":   dict(min_freq=28, max_freq=400, onset=0.45, frame=0.3, min_ms=90, mono=True),
    "piano":  dict(min_freq=27, max_freq=4200, onset=0.5, frame=0.3, min_ms=60, mono=False),
    "guitar": dict(min_freq=70, max_freq=1500, onset=0.5, frame=0.3, min_ms=80, mono=False),
    "other":  dict(min_freq=40, max_freq=3000, onset=0.55, frame=0.35, min_ms=100, mono=False),
}
DEFAULT_SETTINGS = dict(min_freq=30, max_freq=3000, onset=0.5, frame=0.3, min_ms=100, mono=False)
NOT_PITCHED = {"drums"}
METHOD = "Basic Pitch (Spotify, icassp-2022 model)"


def pitched_stems(stems: list[str]) -> list[str]:
    return [s for s in stems if s not in NOT_PITCHED]


def one_at_a_time(notes: list[list[float]]) -> list[list[float]]:
    """Monophonic clean-up: where notes overlap, the louder one wins and the other is cut back
    (or dropped if hardly anything is left). For bass lines and vocal melodies."""
    out: list[list[float]] = []
    for n in sorted(notes, key=lambda n: -n[3]):          # loudest first
        s, e = n[0], n[1]
        for o in out:
            if o[0] < e and s < o[1]:                      # overlaps an accepted note
                if o[0] <= s:
                    s = max(s, o[1])
                else:
                    e = min(e, o[0])
            if e - s < 0.05:
                break
        if e - s >= 0.05 and (e - s >= 0.08 or (s, e) == (n[0], n[1])):  # drop slivers left by trimming
            out.append([s, e, n[2], n[3]])
    out.sort(key=lambda n: n[0])
    # A note can come out as a short piece + the rest, back to back: join those. (Back-to-back notes
    # of a normal length are real repeated notes: Basic Pitch ends a note where the next one starts.)
    joined: list[list[float]] = []
    for n in out:
        if joined and joined[-1][2] == n[2] and n[0] - joined[-1][1] < 0.005 \
                and min(n[1] - n[0], joined[-1][1] - joined[-1][0]) < 0.15:
            joined[-1][1] = n[1]
            joined[-1][3] = max(joined[-1][3], n[3])
        else:
            joined.append(n)
    return joined


def join_legato(notes: list[list[float]], gap: float = 0.1, blip: float = 0.13) -> list[list[float]]:
    """For one-note-at-a-time lines: a held note that wobbles (vibrato) comes out as many short
    notes. Join same-pitch notes with tiny gaps, and fold short blips a semitone away back into
    the note around them."""
    notes = sorted(notes, key=lambda n: n[0])
    # 1) a short blip between two notes of the same pitch, a semitone or two away: it's wobble
    cleaned: list[list[float]] = []
    for i, n in enumerate(notes):
        prev = cleaned[-1] if cleaned else None
        nxt = notes[i + 1] if i + 1 < len(notes) else None
        if (n[1] - n[0] < blip and prev and nxt and prev[2] == nxt[2] and abs(n[2] - prev[2]) <= 2
                and n[0] - prev[1] < gap and nxt[0] - n[1] < gap):
            prev[1] = n[1]
            continue
        cleaned.append(list(n))
    # 2) same pitch, (almost) touching: one note
    out: list[list[float]] = []
    for n in cleaned:
        if out and out[-1][2] == n[2] and n[0] - out[-1][1] < gap:
            last = out[-1]
            total = (last[1] - last[0]) + (n[1] - n[0])
            last[3] = round((last[3] * (last[1] - last[0]) + n[3] * (n[1] - n[0])) / max(total, 1e-9), 3)
            last[1] = n[1]
        else:
            out.append(list(n))
    return out


def detect(mono: np.ndarray, stem: str, progress: Callable[[float], None] | None = None) -> list[list[float]]:
    """mono: float audio at 22 050 Hz. Returns [[start, end, pitch, velocity], ...] sorted by start."""
    from . import basic_pitch as bp

    cfg = SETTINGS.get(library.kind_of(stem), DEFAULT_SETTINGS)
    out = bp.run_inference(mono.astype(np.float32), bp.Model(), progress=progress)
    min_len = int(round(cfg["min_ms"] / 1000 * bp.AUDIO_SAMPLE_RATE / bp.FFT_HOP))
    events = bp.output_to_notes_polyphonic(
        out["note"], out["onset"], onset_thresh=cfg["onset"], frame_thresh=cfg["frame"],
        min_note_len=min_len, infer_onsets=True, max_freq=cfg["max_freq"], min_freq=cfg["min_freq"],
        melodia_trick=True,
    )
    times = bp.model_frames_to_time(out["note"].shape[0])
    notes = [[round(float(times[s]), 3), round(float(times[min(e, len(times) - 1)]), 3), int(p), round(float(a), 3)]
             for s, e, p, a in events]
    if cfg["mono"]:
        notes = one_at_a_time(notes)
    if cfg.get("legato"):   # (not for bass: repeated plucks on one note are real notes)
        notes = join_legato(notes)
    return sorted(notes, key=lambda n: (n[0], n[2]))


def _run_for(slug: str, run: str | None) -> dict:
    folder = library.song_dir(slug)
    summary = library.song_summary(folder)
    runs = summary["runs"]
    chosen = next((r for r in runs if r["name"] == (run or summary["run"])), runs[0] if runs else None)
    if not chosen:
        raise RuntimeError("Separate the song first: notes are found in the stems.")
    return chosen


def notes_dir(slug: str):
    return library.song_dir(slug) / "notes"


# Basic Pitch's notes stay where they always were (notes/<stem>.json); other engines'
# notes go in notes/<engine>/<stem>.json. notes/choice.json: which engine each stem shows.
def notes_file(slug: str, stem: str, engine: str = "basic_pitch"):
    stem = library._check_name(stem)
    if engine == "basic_pitch":
        return notes_dir(slug) / f"{stem}.json"
    return notes_dir(slug) / library._check_name(engine) / f"{stem}.json"


# Notes found only as a clue for the chords ("Original + notes"): not shown anywhere, but used
# straight away if the same notes are asked for later.
FOR_CHORDS = "for-chords"


def read_for_chords(slug: str, stem: str) -> dict | None:
    try:
        return json.loads((notes_dir(slug) / FOR_CHORDS / f"{library._check_name(stem)}.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _reuse(slug: str, stem: str, engine: str, run_name: str) -> bool:
    """Asked for the first time, but already found for the chords: show those notes. True if done."""
    path, clue = notes_file(slug, stem, engine), read_for_chords(slug, stem)
    if path.exists() or not clue or clue.get("run") != run_name or clue.get("engine") != engine:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(clue, separators=(",", ":")), encoding="utf-8")
    return True


def choices(slug: str) -> dict[str, str]:
    p = notes_dir(slug) / "choice.json"
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    except json.JSONDecodeError:
        return {}


def choose(slug: str, stem: str, engine: str) -> dict[str, str]:
    from . import note_engines

    if engine not in note_engines.ENGINES:
        raise ValueError(f"Unknown note engine '{engine}'.")
    current = choices(slug)
    current[library._check_name(stem)] = engine
    notes_dir(slug).mkdir(exist_ok=True)
    (notes_dir(slug) / "choice.json").write_text(json.dumps(current, indent=1), encoding="utf-8")
    return current


def found_engines(slug: str) -> dict[str, list[str]]:
    """{stem: engines that have notes for it}."""
    from . import note_engines

    out: dict[str, list[str]] = {}
    d = notes_dir(slug)
    if not d.is_dir():
        return out
    for engine in note_engines.ENGINES:
        folder = d if engine == "basic_pitch" else d / engine
        for p in sorted(folder.glob("*.json")) if folder.is_dir() else []:
            if p.name != "choice.json":
                out.setdefault(p.stem, []).append(engine)
    return out


def transcribe(slug: str, stems: list[str] | None = None, run: str | None = None, *,
               engine: str = "auto", device: str = "auto", for_chords: bool = False,
               progress: Callable[[float], None] | None = None,
               should_cancel: Callable[[], bool] | None = None,
               log: Callable[[str], None] = print) -> list[str]:
    """Find the notes of the given stems (default: every pitched stem the engine does) with
    one engine (note_engines.py), or with "auto" each stem's default engine
    (note_engines.STEM_DEFAULTS), falling back to Basic Pitch where that can't run.
    for_chords: keep them in FOR_CHORDS instead of showing them. Returns the stems done."""
    from . import note_engines

    chosen = _run_for(slug, run)
    todo = [s for s in (stems or pitched_stems(chosen["stems"])) if s in library.every_track(chosen)
            and s not in NOT_PITCHED]
    auto = engine == "auto"
    if not auto and engine != "basic_pitch":
        if stems is None:
            todo = [s for s in todo if engine in note_engines.for_stem(s)]
        elif any(engine not in note_engines.for_stem(s) for s in todo):
            raise RuntimeError(f"{note_engines.ENGINES[engine]['name']} doesn't do "
                               f"{', '.join(s for s in todo if engine not in note_engines.for_stem(s))}.")
    if not todo:
        raise RuntimeError("No pitched stems to look at.")
    out_dir = notes_dir(slug)
    out_dir.mkdir(exist_ok=True)
    from .separate import Cancelled

    unusable: set[str] = set()   # auto: engines that failed once here (don't try them for every stem)
    for k, stem in enumerate(todo):
        if should_cancel and should_cancel():
            raise Cancelled()
        step = (lambda f, k=k: progress and progress((k + f * 0.95) / len(todo)))
        use = note_engines.default_for(stem) if auto else engine
        if use in unusable:
            use = "basic_pitch"
        if not for_chords and _reuse(slug, stem, use, chosen["name"]):
            log(f"Finding the {library.spoken(stem)} notes")   # already done for the chords
            if progress:
                progress((k + 1) / len(todo))
            continue
        if use != "basic_pitch":
            try:
                notes, info = _with_engine(use, slug, chosen["name"], stem, device, log, step, should_cancel)
            except Cancelled:
                raise
            except Exception as e:
                if not auto:
                    raise
                unusable.add(use)
                log(f"{note_engines.ENGINES[use]['name']} couldn't run here ({e}). Using Basic Pitch instead.")
                use = "basic_pitch"
                if not for_chords and _reuse(slug, stem, use, chosen["name"]):
                    if progress:
                        progress((k + 1) / len(todo))
                    continue
        if use == "basic_pitch":
            log(f"Finding the {library.spoken(stem)} notes")
            audio = audio_io.load(library.stem_file(slug, chosen["name"], stem), 22050, 2).mean(axis=0)
            notes = detect(audio, stem, progress=lambda f: step(f * 0.6))
            info = {"method": METHOD, "settings": SETTINGS.get(library.kind_of(stem), DEFAULT_SETTINGS)}
        engine_used = use
        data = {
            "version": 1,
            "stem": stem,
            "engine": engine_used,
            "run": chosen["name"],
            "start": chosen.get("start", 0.0),     # an excerpt run starts later in the song
            **info,
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "notes": notes,
        }
        path = notes_dir(slug) / FOR_CHORDS / f"{stem}.json" if for_chords else notes_file(slug, stem, engine_used)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
        if progress:
            progress((k + 1) / len(todo))
    return todo


def _with_engine(engine, slug, run_name, stem, device, log, step, should_cancel):
    """A stem's notes with one of note_engines' models, with Basic Pitch's clean-up."""
    from . import devices, note_engines

    log(f"Finding the {library.spoken(stem)} notes with {note_engines.ENGINES[engine]['name']}")
    notes, info = note_engines.find(engine, stem, library.stem_file(slug, run_name, stem),
                                    devices.pick(device or "auto"), log=log, progress=step,
                                    should_cancel=should_cancel)
    cfg = SETTINGS.get(library.kind_of(stem), DEFAULT_SETTINGS)   # the same clean-up as Basic Pitch's
    if cfg.get("mono"):
        notes = one_at_a_time(notes)
    if cfg.get("legato"):
        notes = join_legato(notes)
    return notes, info


def shown_engine(slug: str, stem: str) -> str | None:
    """The engine whose notes a stem shows: the song's choice, else the stem's default, else
    Basic Pitch, else whatever there is (only ones that have notes for it)."""
    from . import note_engines

    found = found_engines(slug).get(stem, [])
    for e in (choices(slug).get(stem), note_engines.default_for(stem), "basic_pitch"):
        if e and e in found:
            return e
    return found[0] if found else None


def read(slug: str, stem: str, engine: str | None = None) -> dict | None:
    """A stem's notes from one engine; engine None = the one it shows (shown_engine), so the
    chord finder and MIDI export use the same notes as the piano roll."""
    if engine is None:
        engine = shown_engine(slug, stem) or "basic_pitch"
    p = notes_file(slug, stem, engine)
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    data.setdefault("engine", "basic_pitch")
    return data


def available(slug: str) -> list[str]:
    return sorted(found_engines(slug))


# --- MIDI -----------------------------------------------------------------------------------
def to_midi(notes: list[list[float]], bpm: float | None = None, transpose: int = 0, name: str = "",
            program: int = 0) -> bytes:
    """A type-1 MIDI file: the notes at their real times, with the song's tempo so a DAW's bars
    line up roughly (exactly, if the tempo doesn't drift)."""
    import mido

    bpm = bpm or 120.0
    tpb = 480
    mid = mido.MidiFile(type=1, ticks_per_beat=tpb)
    meta = mido.MidiTrack()
    meta.append(mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(bpm), time=0))
    if name:
        meta.append(mido.MetaMessage("track_name", name=name, time=0))
    mid.tracks.append(meta)
    track = mido.MidiTrack()
    track.append(mido.Message("program_change", program=program, time=0))
    events = []
    for s, e, p, v in notes:
        pitch = int(p) + int(transpose)
        if not 0 <= pitch <= 127:
            continue
        vel = int(np.clip(round(30 + 97 * float(v)), 1, 127))
        events.append((s, 1, pitch, vel))
        events.append((e, 0, pitch, 0))
    events.sort(key=lambda x: (x[0], x[1]))   # note-offs before note-ons at the same time
    last_tick = 0
    for t, on, pitch, vel in events:
        tick = int(round(t * bpm / 60 * tpb))
        msg = "note_on" if on else "note_off"
        track.append(mido.Message(msg, note=pitch, velocity=vel, time=max(0, tick - last_tick)))
        last_tick = max(last_tick, tick)
    mid.tracks.append(track)
    buf = io.BytesIO()
    mid.save(file=buf)
    return buf.getvalue()


GM_PROGRAMS = {"piano": 0, "guitar": 25, "bass": 33, "vocals": 52, "other": 48,
               "electric-guitar": 27, "acoustic-guitar": 25, "keys-piano": 0, "keys-electric-piano": 4,
               "keys-organ": 16, "keys-synth": 81, "keys-rest": 48}
