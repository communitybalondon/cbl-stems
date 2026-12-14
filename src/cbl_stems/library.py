"""The song library: one folder per song in data/library/<song-slug>/.

    source.<ext>                     the original file, untouched
    stems/<run>/<stem>.flac          stems from one separation run
    stems/<run>/run.json             how that run was made
    project.json                     title, chosen run, mixer settings (saved by the app)
    exports/                         files written by Export

This module only reads and writes those files. It doesn't import PyTorch, so the
app starts quickly.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import soundfile as sf

from . import paths

# What Import accepts. Video files are fine: only their audio is used (needs ffmpeg).
AUDIO_EXTENSIONS = {".wav", ".flac", ".mp3", ".m4a", ".aac", ".aif", ".aiff", ".ogg", ".opus", ".wma"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi"}
IMPORT_EXTENSIONS = AUDIO_EXTENSIONS | VIDEO_EXTENSIONS

# Stems are shown in this order when present (anything else goes at the end).
STEM_ORDER = ["vocals", "guitar", "piano", "bass", "drums", "other"]

_SAFE_NAME = re.compile(r"^[\w\-.]+$", re.UNICODE)


def slugify(name: str) -> str:
    s = re.sub(r"[^\w\- ]+", "", name, flags=re.UNICODE).strip().lower()
    return re.sub(r"[\s_]+", "-", s) or "song"


def library_dir() -> Path:
    d = paths.app_home() / "library"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _check_name(name: str) -> str:
    """Folder/file names coming from the browser must be plain names (no ../ tricks)."""
    if not name or name in (".", "..") or not _SAFE_NAME.match(name):
        raise KeyError(f"Not a valid name: {name!r}")
    return name


def song_dir(slug: str) -> Path:
    d = library_dir() / _check_name(slug)
    if not d.is_dir():
        raise KeyError(f"No song called '{slug}' in the library.")
    return d


def source_file(folder: Path) -> Path | None:
    found = sorted(folder.glob("source.*"))
    return found[0] if found else None


def audio_duration(path: Path) -> float | None:
    """Length in seconds, or None if it can't be read quickly."""
    try:
        info = sf.info(str(path))
        return round(info.frames / info.samplerate, 2)
    except Exception:
        pass
    ffprobe = paths.ffmpeg("ffprobe")
    if ffprobe:
        try:
            out = subprocess.run(
                [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
                capture_output=True, text=True, timeout=20, **paths.no_window(),
            )
            return round(float(out.stdout.strip()), 2)
        except Exception:
            pass
    return None


# --- project.json -------------------------------------------------------------
def read_project(folder: Path) -> dict:
    p = folder / "project.json"
    if p.is_file():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}
    return {}


def write_project(folder: Path, data: dict) -> None:
    p = folder / "project.json"
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)  # never leaves a half-written file


def update_project(slug: str, changes: dict) -> dict:
    """Merge the given top-level keys into project.json (only keys the app owns)."""
    folder = song_dir(slug)
    data = read_project(folder)
    for key in ("title", "run", "mixer", "ui"):
        if key in changes:
            data[key] = changes[key]
    write_project(folder, data)
    return data


# --- import -------------------------------------------------------------------
def unique_slug(title: str) -> str:
    base = slugify(title)
    slug, n = base, 2
    while (library_dir() / slug).exists():
        slug, n = f"{base}-{n}", n + 1
    return slug


def import_file(src: Path, original_name: str, move: bool = False) -> str:
    """Add a song to the library. Returns its slug.

    `move=True` moves `src` (used for uploads already sitting in a temp file);
    otherwise it is copied and the original is left alone.
    """
    ext = Path(original_name).suffix.lower()
    if ext not in IMPORT_EXTENSIONS:
        raise ValueError(f"{original_name}: unsupported file type. Use WAV, FLAC, MP3, M4A or a video file.")
    title = Path(original_name).stem.strip() or "Song"
    slug = unique_slug(title)
    folder = library_dir() / slug
    folder.mkdir(parents=True)
    dest = folder / f"source{ext}"
    if move:
        shutil.move(str(src), dest)
    else:
        shutil.copy2(src, dest)
    write_project(folder, {
        "title": title,
        "source": {
            "file": dest.name,
            "original_name": original_name,
            "duration": audio_duration(dest),
            "imported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        },
    })
    return slug


def remove_song(slug: str) -> Path:
    """Move a song folder into data/trash/ (nothing is deleted for good)."""
    folder = song_dir(slug)
    trash = paths.app_home() / "trash"
    trash.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = trash / f"{slug}-{stamp}"
    shutil.move(str(folder), dest)
    return dest


# --- reading songs and runs ---------------------------------------------------
def _stem_sort_key(name: str) -> tuple[int, str]:
    return (STEM_ORDER.index(name) if name in STEM_ORDER else len(STEM_ORDER), name)


def _excerpt_start(run_name: str) -> float:
    m = re.search(r"__excerpt-([\d.]+)s-", run_name)
    return float(m.group(1)) if m else 0.0


def list_runs(folder: Path) -> list[dict]:
    """Every separation run of a song that has at least one stem file."""
    runs = []
    stems_root = folder / "stems"
    if not stems_root.is_dir():
        return runs
    for run_dir in sorted(p for p in stems_root.iterdir() if p.is_dir()):
        files = {p.stem for p in run_dir.glob("*.flac")}
        if not files:
            continue
        info = {}
        if (run_dir / "run.json").is_file():
            try:
                info = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                info = {}
        runs.append({
            "name": run_dir.name,
            "model_id": info.get("model_id", run_dir.name.split("__")[0]),
            "model_name": info.get("model_name", run_dir.name),
            "excerpt": "__excerpt-" in run_dir.name,
            # where the excerpt starts in the song (the beat grid is for the whole song)
            "start": _excerpt_start(run_dir.name),
            "stems": sorted(files, key=_stem_sort_key),
            "sample_rate": info.get("sample_rate", 44100),
            "gain_db": info.get("gain_db", 0.0),
            "audio_seconds": info.get("audio_seconds"),
            "device_name": info.get("device_name", ""),
            "separate_seconds": info.get("separate_seconds"),
            "residual_db": info.get("residual_db"),
            "finished_at": info.get("finished_at", ""),
            "input_file": info.get("input_file", ""),
        })
    # Full-song runs first, newest first; excerpt (test) runs after them.
    full = [r for r in runs if not r["excerpt"]]
    part = [r for r in runs if r["excerpt"]]
    full.sort(key=lambda r: r["finished_at"], reverse=True)
    part.sort(key=lambda r: r["finished_at"], reverse=True)
    return full + part


def chosen_run(project: dict, runs: list[dict]) -> str | None:
    names = [r["name"] for r in runs]
    if project.get("run") in names:
        return project["run"]
    return names[0] if names else None


def read_analysis(folder: Path) -> dict | None:
    p = folder / "analysis.json"
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def song_summary(folder: Path) -> dict:
    project = read_project(folder)
    analysis = read_analysis(folder)
    runs = list_runs(folder)
    src = source_file(folder)
    source = project.get("source") or {}
    # Songs separated with the command line have no project.json: use the original file name.
    from_cli = next((Path(r["input_file"]).stem for r in runs if r["input_file"]), "")
    title = project.get("title") or from_cli or folder.name.replace("-", " ").title()
    duration = source.get("duration")
    if duration is None and src:
        duration = audio_duration(src)
    return {
        "slug": folder.name,
        "title": title,
        "source_file": src.name if src else None,
        "duration": duration,
        "runs": runs,
        "run": chosen_run(project, runs),
        # Just the headline numbers here; song_details() adds the full beat grid.
        "analysis": None if not analysis else {
            "bpm": (analysis.get("tempo") or {}).get("bpm"),
            "steady": (analysis.get("tempo") or {}).get("steady"),
            "time_signature": (analysis.get("tempo") or {}).get("time_signature"),
            "key": (analysis.get("key") or {}).get("name"),
        },
        "modified": max((p.stat().st_mtime for p in [folder, *folder.glob("stems/*")]), default=0),
    }


def list_songs() -> list[dict]:
    songs = [song_summary(p) for p in library_dir().iterdir() if p.is_dir() and not p.name.startswith(".")]
    songs.sort(key=lambda s: s["title"].lower())
    return songs


def song_details(slug: str) -> dict:
    folder = song_dir(slug)
    out = song_summary(folder)
    out["project"] = read_project(folder)
    out["analysis_full"] = read_analysis(folder)
    return out


def stem_file(slug: str, run: str, stem: str) -> Path:
    p = song_dir(slug) / "stems" / _check_name(run) / f"{_check_name(stem)}.flac"
    if not p.is_file():
        raise KeyError(f"No stem '{stem}' in run '{run}'.")
    return p


def run_info(slug: str, run: str) -> dict:
    for r in list_runs(song_dir(slug)):
        if r["name"] == run:
            return r
    raise KeyError(f"No run '{run}' for song '{slug}'.")
