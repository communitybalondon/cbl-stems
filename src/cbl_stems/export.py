"""Export stems or a mix to WAV/FLAC files in the song's exports/ folder.

The mix is rendered here, from the 24-bit stem files, using the same maths as the
player in the browser (volume in dB, Web Audio's stereo pan law, mute/solo). So
what you export is what you heard.
"""

from __future__ import annotations

import os
import re
import zipfile
from pathlib import Path

import numpy as np
import soundfile as sf

from . import library

FORMATS = {"wav": ("WAV", "PCM_24"), "flac": ("FLAC", "PCM_24")}
CEILING = 0.999   # highest sample value written (just under 0 dBFS)


def db_to_gain(db: float) -> float:
    return 0.0 if db <= -60 else float(10 ** (db / 20))   # the fader's bottom (-60) means off, as in the player


def apply_pan(stereo: np.ndarray, pan: float) -> np.ndarray:
    """Pan a (2, samples) signal exactly like the browser's StereoPannerNode.

    For stereo input, panning left keeps the left channel and folds part of the
    right channel into it (equal-power), and the other way round.
    """
    pan = float(np.clip(pan, -1, 1))
    if pan == 0:
        return stereo
    left, right = stereo[0], stereo[1]
    x = pan + 1 if pan <= 0 else pan
    gl, gr = np.cos(x * np.pi / 2), np.sin(x * np.pi / 2)
    if pan <= 0:
        return np.stack([left + right * gl, right * gr])
    return np.stack([left * gl, right + left * gr])


def audible_stems(mixer: dict, stems: list[str]) -> list[str]:
    """Mute and solo, as in the player: if anything is soloed, only soloed stems play. A group's
    solo (the row above its parts) plays the parts that aren't muted; its mute covers them all."""
    settings = mixer.get("stems", {})

    def on(name: str | None, what: str) -> bool:
        return bool(name and settings.get(name, {}).get(what))

    group = {s: library.PART_GROUP.get(s) for s in stems}
    if any(on(s, "solo") or on(group[s], "solo") for s in stems):
        return [s for s in stems if on(s, "solo") or (on(group[s], "solo") and not on(s, "mute"))]
    return [s for s in stems if not on(s, "mute") and not on(group[s], "mute")]


def _read(path: Path, start: float, end: float | None) -> tuple[np.ndarray, int]:
    sr = sf.info(str(path)).samplerate
    a = int(round(start * sr))
    b = int(round(end * sr)) if end else None
    data, sr = sf.read(str(path), start=a, stop=b, dtype="float32", always_2d=True)
    if data.shape[1] == 1:
        data = np.repeat(data, 2, axis=1)
    return data.T[:2], sr


def safe_filename(text: str) -> str:
    """Letters (any language), digits, spaces and . _ - only."""
    text = re.sub(r"[^\w .\-]+", " ", text, flags=re.UNICODE)
    return re.sub(r"\s+", " ", text).strip(" .") or "export"


def _time_label(t: float) -> str:
    t = round(t, 1)
    m, s = int(t // 60), t % 60
    return f"{m}m{s:02.0f}s" if s == int(s) else f"{m}m{s:04.1f}s"


def mix_label(mixer: dict, stems: list[str]) -> str:
    playing = audible_stems(mixer, stems)
    if len(playing) == len(stems):
        return "mix"
    if not playing:
        return "mix - silent"
    left_out = [s for s in stems if s not in playing]

    def named(some: list[str]) -> str:   # a group whose parts are all there is named once
        names = []
        for s in some:
            g = library.PART_GROUP.get(s)
            whole = g and all(p in some for p in stems if library.PART_GROUP.get(p) == g)
            names.append(g if whole else library.spoken(s))
        return ", ".join(dict.fromkeys(names))

    if len(left_out) <= len(playing):
        return "mix without " + named(left_out)
    return "mix " + named(playing) + " only"


def retune(audio: np.ndarray, sr: int, semitones: float = 0, speed: float = 1.0) -> np.ndarray:
    """Key change and/or speed change (pitch kept) with Signalsmith Stretch, like the player.

    audio is (channels, samples); all channels are processed together, so stems
    processed in one go still line up and add up.
    """
    if not semitones and speed == 1:
        return audio
    import python_stretch as ps

    st = ps.Signalsmith.Stretch()
    st.preset(audio.shape[0], sr)
    st.setTransposeSemitones(float(semitones), 8000 / sr)   # same tonality limit as the browser
    st.setTimeFactor(float(speed))                           # 0.8 = slower
    return st.process(np.ascontiguousarray(audio, dtype=np.float32))


def retune_tracks(tracks: dict[str, np.ndarray], sr: int, semitones: float, speed: float, *,
                  keep_tone: bool = False, drums_keep_pitch: bool = False, hq: bool = False) -> dict[str, np.ndarray]:
    """Key/speed change for several stems, as the player does it: the drums can keep their
    pitch; with hq, the key change is Rubber Band R3 (formant-preserving with keep_tone),
    stem by stem, then the speed change (Signalsmith) for all of them together. Without hq
    it's Signalsmith for all (no formant option there). Every path keeps the timing, so the
    stems still line up."""
    if not tracks or (not semitones and speed == 1):
        return tracks
    n = min(a.shape[1] for a in tracks.values())
    tracks = {s: a[:, :n] for s, a in tracks.items()}
    still = [s for s in tracks if drums_keep_pitch and s == "drums"]
    moved = [s for s in tracks if s not in still]
    out: dict[str, np.ndarray] = {}

    def together(names: list[str], semis: float) -> None:
        if not names:
            return
        y = retune(np.concatenate([tracks[s] for s in names]), sr, semis, speed)
        out.update({s: y[2 * i: 2 * i + 2] for i, s in enumerate(names)})

    if hq and semitones and moved:
        from concurrent.futures import ThreadPoolExecutor

        from . import pitch_hq

        with ThreadPoolExecutor(max(1, min(len(moved), os.cpu_count() or 2))) as ex:
            shifted = dict(zip(moved, ex.map(lambda s: pitch_hq.shift(tracks[s], sr, semitones, keep_tone), moved)))
        tracks = {**tracks, **shifted}
        together(moved, 0)
    else:
        together(moved, semitones)
    together(still, 0)
    m = min(a.shape[1] for a in out.values())
    return {s: out[s][:, :m] for s in tracks}


def _retune_label(semitones: float, speed: float) -> str:
    parts = []
    if semitones:
        parts.append(f"{semitones:+g} st")
    if speed != 1:
        parts.append(f"{round(speed * 100)}%")
    return f" ({', '.join(parts)})" if parts else ""


def _write(path: Path, audio: np.ndarray, sr: int, fmt: str) -> None:
    container, subtype = FORMATS[fmt]
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), np.clip(audio.T, -1, 1), sr, format=container, subtype=subtype)


def export(slug: str, run: str, *, kind: str, stems: list[str] | None = None, mixer: dict | None = None,
           fmt: str = "wav", start: float = 0.0, end: float | None = None,
           semitones: float = 0, speed: float = 1.0, keep_tone: bool = False, drums_keep_pitch: bool = False,
           hq: bool = False) -> dict:
    """kind: "stems" (one file per selected stem) or "mix" (one file, the mixer as set).
    semitones / speed: key change and speed change (pitch kept), as in the player, with
    its pitch options (see retune_tracks).

    Returns {"folder", "files": [names], "download": name, "gain_db", "note"}.
    """
    if fmt not in FORMATS:
        raise ValueError(f"Format must be one of: {', '.join(FORMATS)}")
    if kind not in ("stems", "mix"):
        raise ValueError("kind must be 'stems' or 'mix'")
    info = library.run_info(slug, run)
    folder = library.song_dir(slug)
    title = safe_filename(library.song_summary(folder)["title"])
    out_dir = folder / "exports"
    start = max(0.0, float(start or 0))
    end = float(end) if end else None
    if end is not None and end <= start:
        raise ValueError("The end of the range must be after the start.")
    if not -12 <= semitones <= 12 or not 0.25 <= speed <= 2:
        raise ValueError("Key change must be within ±12 semitones and speed between 25% and 200%.")
    suffix = f" ({_time_label(start)}-{_time_label(end)})" if (start or end) else ""
    suffix += _retune_label(semitones, speed)
    mixer = mixer or {}
    tracks_shown = library.playing_tracks(info, mixer)

    def undo(track: str) -> float:   # files are turned down when written, if they would clip: turn them back up
        return 10 ** (-library.track_gain_db(info, track) / 20)

    if kind == "stems":
        chosen = [s for s in (stems or tracks_shown) if s in library.every_track(info)]
        if not chosen:
            raise ValueError("Pick at least one stem.")
        tracks = {}
        sr = 44100
        for s in chosen:
            tracks[s], sr = _read(library.stem_file(slug, run, s), start, end)
            tracks[s] = tracks[s] * undo(s)
        tracks = retune_tracks(tracks, sr, semitones, speed, keep_tone=keep_tone,
                               drums_keep_pitch=drums_keep_pitch, hq=hq)
        peak = max(float(np.abs(a).max(initial=0)) for a in tracks.values())
        gain = 1.0 if peak <= CEILING else CEILING / peak   # same gain for all: they still add up
        names = []
        for s, audio in tracks.items():
            name = f"{title} - {library.spoken(s)}{suffix}.{fmt}"
            _write(out_dir / name, audio * gain, sr, fmt)
            names.append(name)
        note = "" if gain == 1.0 else f"Turned down {-20 * np.log10(gain):.1f} dB so no stem clips."
    else:
        settings = mixer.get("stems", {})
        playing = audible_stems(mixer, tracks_shown)
        sr = 44100
        parts = {}
        for s in playing:
            audio, sr = _read(library.stem_file(slug, run, s), start, end)
            audio = audio * undo(s)
            for row in (s, library.PART_GROUP.get(s)):   # its own fader and pan, then its group's
                st = settings.get(row, {}) if row else {}
                audio = apply_pan(audio * db_to_gain(float(st.get("volume_db", 0.0))), float(st.get("pan", 0.0)))
            parts[s] = audio
        if not parts:  # everything muted: write silence of the right length
            ref, sr = _read(library.stem_file(slug, run, info["stems"][0]), start, end)
            mix = retune(np.zeros_like(ref), sr, semitones, speed)
        else:
            parts = retune_tracks(parts, sr, semitones, speed, keep_tone=keep_tone,
                                  drums_keep_pitch=drums_keep_pitch, hq=hq)
            mix = sum(parts.values())
        mix = mix * db_to_gain(float(mixer.get("master_db", 0.0)))
        peak = float(np.abs(mix).max(initial=0))
        gain = 1.0 if peak <= CEILING else CEILING / peak
        name = f"{title} - {mix_label(mixer, tracks_shown)}{suffix}.{fmt}"
        _write(out_dir / name, mix * gain, sr, fmt)
        names = [name]
        note = "" if gain == 1.0 else f"Turned down {-20 * np.log10(gain):.1f} dB so the mix doesn't clip."

    download = names[0]
    if len(names) > 1:
        download = f"{title} - stems{suffix}.zip"
        with zipfile.ZipFile(out_dir / download, "w", compression=zipfile.ZIP_STORED) as z:
            for n in names:
                z.write(out_dir / n, arcname=n)
    return {"folder": str(out_dir), "files": names, "download": download,
            "gain_db": round(20 * np.log10(max(gain, 1e-9)), 2), "note": note}


def export_path(slug: str, filename: str) -> Path:
    if "/" in filename or "\\" in filename or filename.startswith("."):
        raise KeyError("Bad file name.")
    p = library.song_dir(slug) / "exports" / filename
    if not p.is_file():
        raise KeyError(f"No exported file '{filename}'.")
    return p
