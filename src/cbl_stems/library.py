"""The song library: one folder per song in data/library/<song-slug>/.

    source.<ext>                     the original file, untouched
    stems/<run>/<stem>.flac          stems from one separation run
    stems/<run>/run.json             how that run was made
    stems/<run>/parts/<group>/...    guitar or keys split further (split.py)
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

# Parts of a stem that was split further (split.py): the group each belongs to, and the kind of
# stem it's treated as when finding notes or writing a score.
PART_GROUP = {
    "electric-guitar": "guitar", "acoustic-guitar": "guitar",
    "keys-piano": "keys", "keys-electric-piano": "keys", "keys-organ": "keys", "keys-synth": "keys",
    "keys-rest": "keys",
}
PART_KIND = {
    "electric-guitar": "guitar", "acoustic-guitar": "guitar", "keys-piano": "piano", "keys-electric-piano": "piano",
    "keys-organ": "other", "keys-synth": "other", "keys-rest": "other",
}


def kind_of(stem: str) -> str:
    """"electric-guitar" -> "guitar"; a plain stem is its own kind."""
    return PART_KIND.get(stem, stem)


def spoken(stem: str) -> str:
    """A stem's name in file names and messages: "electric-guitar" -> "electric guitar"."""
    return stem.replace("-", " ") if stem in PART_GROUP else stem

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
    if "title" in changes:
        title = " ".join(str(changes["title"] or "").split())[:200]
        if not title:
            raise ValueError("The song needs a name.")
        changes = {**changes, "title": title}
        _retitle_cifra(folder, title)
    for key in ("title", "run", "mixer", "ui"):
        if key in changes:
            data[key] = changes[key]
    write_project(folder, data)
    return data


def _retitle_cifra(folder: Path, title: str) -> None:
    """The cifra keeps the title for its PDF heading: follow a rename."""
    p = folder / "cifra.json"
    if not p.is_file():
        return
    try:
        cifra = json.loads(p.read_text(encoding="utf-8"))
        cifra["title"] = title
        p.write_text(json.dumps(cifra, ensure_ascii=False, indent=1), encoding="utf-8")
    except (OSError, json.JSONDecodeError):
        pass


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
            **_splits(run_dir),
        })
    # Full-song runs first, newest first; excerpt (test) runs after them.
    full = [r for r in runs if not r["excerpt"]]
    part = [r for r in runs if r["excerpt"]]
    full.sort(key=lambda r: r["finished_at"], reverse=True)
    part.sort(key=lambda r: r["finished_at"], reverse=True)
    return full + part


def _splits(run_dir: Path) -> dict:
    """What has been split further: {"splits": {group: split.json}, "heard": {group: models already run}}."""
    from . import split

    done, ran = {}, {}
    if (run_dir / "parts").is_dir():
        for group in split.GROUPS:
            try:
                data = json.loads((run_dir / "parts" / group / "split.json").read_text(encoding="utf-8"))
                if all((run_dir / "parts" / group / f"{p}.flac").is_file() for p in data["parts"]):
                    done[group] = data
            except (OSError, ValueError, KeyError):
                pass
            if found := split.heard(run_dir, group):
                ran[group] = found
    return {"splits": done, "heard": ran}


def every_track(run: dict) -> list[str]:
    """A run's stems and every part they were split into."""
    return [*run["stems"], *(p for s in run["splits"].values() for p in s["parts"])]


def playing_tracks(run: dict, mixer: dict | None) -> list[str]:
    """The tracks in the mixer, in order: a group that is shown split (mixer["split"]) has its
    parts in place of its stems."""
    shown = [g for g in (mixer or {}).get("split") or [] if g in run["splits"]]
    out: list[str] = []
    for stem in run["stems"]:
        group = next((g for g in shown if stem in run["splits"][g]["of"]), None)
        if group is None:
            out.append(stem)
        elif stem == next(s for s in run["stems"] if s in run["splits"][group]["of"]):
            out += run["splits"][group]["parts"]
    return out


def track_gain_db(run: dict, track: str) -> float:
    """How much a track's file was turned down when written, in dB (0 or less)."""
    split = run["splits"].get(PART_GROUP.get(track, ""), {})
    return float(run.get("gain_db") or 0.0) + float(split.get("gain_db") or 0.0)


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
        # The key change and speed last used in the player (shown in the library).
        "transpose": int((project.get("ui") or {}).get("transpose") or 0),
        "speed": float((project.get("ui") or {}).get("speed") or 1.0),
        "has_lyrics": (folder / "lyrics.json").is_file() or (folder / "cifra.json").is_file(),
    }


# --- search ----------------------------------------------------------------------
def _plain(text: str) -> str:
    """Lower case, no accents, only letters/digits/spaces: "Coração!" -> "coracao"."""
    import unicodedata

    text = unicodedata.normalize("NFD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).lower()
    return " ".join("".join(ch if ch.isalnum() else " " for ch in text).split())


def lyric_lines(folder: Path) -> list[str]:
    """Every lyrics line known for a song: the cifra (with any edits), pasted lyrics,
    and what Whisper heard. Duplicates removed."""
    lines: list[str] = []
    for name in ("cifra.json", "lyrics.json"):
        p = folder / name
        if not p.is_file():
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        for b in data.get("blocks") or []:
            if b.get("type") == "line":
                lines.append(" ".join(w.get("text", "") for w in b.get("words") or []))
        lines += [ln for ln in (data.get("pasted_text") or "").splitlines() if ln.strip() and not ln.strip().startswith("[")]
        words = data.get("words") or []
        for ln in data.get("lines") or []:
            lines.append(" ".join(w.get("text", "") for w in words[ln.get("first", 0): ln.get("last", -1) + 1]))
    seen, out = set(), []
    for ln in lines:
        key = _plain(ln)
        if key and key not in seen:
            seen.add(key)
            out.append(ln.strip())
    return out


def search(query: str) -> list[dict]:
    """Songs whose title or lyrics contain every word of the query (accents and case
    ignored). For a lyrics match, the line that matches best is returned to show."""
    terms = _plain(query).split()
    if not terms:
        return []
    found = []
    for folder in sorted(p for p in library_dir().iterdir() if p.is_dir() and not p.name.startswith(".")):
        title = read_project(folder).get("title") or folder.name.replace("-", " ")
        plain_title = _plain(title)
        lines = lyric_lines(folder)
        plain_lines = [_plain(ln) for ln in lines]
        everything = " ".join([plain_title, *plain_lines])
        if not all(t in everything for t in terms):
            continue
        in_title = all(t in plain_title for t in terms)
        line = None
        if not in_title and lines:
            best = max(range(len(lines)), key=lambda i: sum(t in plain_lines[i] for t in terms))
            line = lines[best]
        found.append({"slug": folder.name, "in_title": in_title, "line": line})
    return found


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
    folder = song_dir(slug) / "stems" / _check_name(run)
    if stem in PART_GROUP:
        folder = folder / "parts" / PART_GROUP[stem]
    p = folder / f"{_check_name(stem)}.flac"
    if not p.is_file():
        raise KeyError(f"No stem '{stem}' in run '{run}'.")
    return p


def run_info(slug: str, run: str) -> dict:
    for r in list_runs(song_dir(slug)):
        if r["name"] == run:
            return r
    raise KeyError(f"No run '{run}' for song '{slug}'.")
