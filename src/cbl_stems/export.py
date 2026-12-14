"""Export stems or a mix to WAV/FLAC files in the song's exports/ folder.

The mix is rendered here, from the 24-bit stem files, using the same maths as the
player in the browser (volume in dB, Web Audio's stereo pan law, mute/solo). So
what you export is what you heard.
"""

from __future__ import annotations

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
    """Mute and solo, as in the player: if anything is soloed, only soloed stems play."""
    settings = mixer.get("stems", {})
    soloed = [s for s in stems if settings.get(s, {}).get("solo")]
    if soloed:
        return soloed
    return [s for s in stems if not settings.get(s, {}).get("mute")]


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
    if len(left_out) <= len(playing):
        return "mix without " + ", ".join(left_out)
    return "mix " + ", ".join(playing) + " only"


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
           semitones: float = 0, speed: float = 1.0) -> dict:
    """kind: "stems" (one file per selected stem) or "mix" (one file, the mixer as set).
    semitones / speed: key change and speed change (pitch kept), as in the player.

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
    # The stems were turned down when written, if they would have clipped; turn them back up.
    undo = db_to_gain(-float(info.get("gain_db") or 0.0))
    mixer = mixer or {}

    if kind == "stems":
        chosen = [s for s in (stems or info["stems"]) if s in info["stems"]]
        if not chosen:
            raise ValueError("Pick at least one stem.")
        tracks = {}
        sr = 44100
        for s in chosen:
            tracks[s], sr = _read(library.stem_file(slug, run, s), start, end)
        if semitones or speed != 1:
            # all stems in one go (2 channels each), so they stay locked together
            n = min(a.shape[1] for a in tracks.values())
            together = retune(np.concatenate([a[:, :n] for a in tracks.values()]), sr, semitones, speed)
            tracks = {s: together[2 * i: 2 * i + 2] for i, s in enumerate(tracks)}
        peak = max(float(np.abs(a).max(initial=0)) for a in tracks.values()) * undo
        gain = undo if peak <= CEILING else undo * CEILING / peak   # same gain for all: they still add up
        names = []
        for s, audio in tracks.items():
            name = f"{title} - {s}{suffix}.{fmt}"
            _write(out_dir / name, audio * gain, sr, fmt)
            names.append(name)
        note = "" if gain == undo else f"Turned down {20 * np.log10(undo / gain):.1f} dB so no stem clips."
    else:
        settings = mixer.get("stems", {})
        playing = audible_stems(mixer, info["stems"])
        mix = None
        sr = 44100
        for s in playing:
            audio, sr = _read(library.stem_file(slug, run, s), start, end)
            st = settings.get(s, {})
            audio = apply_pan(audio * undo * db_to_gain(float(st.get("volume_db", 0.0))), float(st.get("pan", 0.0)))
            mix = audio if mix is None else mix + audio
        if mix is None:  # everything muted: write silence of the right length
            ref, sr = _read(library.stem_file(slug, run, info["stems"][0]), start, end)
            mix = np.zeros_like(ref)
        mix = mix * db_to_gain(float(mixer.get("master_db", 0.0)))
        mix = retune(mix, sr, semitones, speed)
        peak = float(np.abs(mix).max(initial=0))
        gain = 1.0 if peak <= CEILING else CEILING / peak
        name = f"{title} - {mix_label(mixer, info['stems'])}{suffix}.{fmt}"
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
