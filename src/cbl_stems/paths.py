"""Where things live on disk."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

# The app folder (…/cbl-stems): the git checkout, or the packaged app's copy of the code
# (see packaging/launcher.py), which has the same layout.
REPO_ROOT = Path(__file__).resolve().parents[2]

# The separation code we build on (ZFTurbo's Music-Source-Separation-Training),
# pinned as a git submodule.
MSST_DIR = Path(os.environ.get("CBL_STEMS_MSST", REPO_ROOT / "vendor" / "msst"))

BUILTIN_REGISTRY = REPO_ROOT / "models" / "registry.yaml"


def app_home() -> Path:
    """Folder for models and the song library.

    Default: the `data` folder inside the app folder, so everything stays in one
    place (git ignores it). Set CBL_STEMS_HOME to put it somewhere else.
    """
    return Path(os.environ.get("CBL_STEMS_HOME", REPO_ROOT / "data")).expanduser()


def models_dir() -> Path:
    """Models: data/models, or CBL_STEMS_MODELS (the packaged app keeps them out of
    the songs folder, so they don't sync to iCloud/OneDrive)."""
    d = Path(os.environ["CBL_STEMS_MODELS"]).expanduser() if os.environ.get("CBL_STEMS_MODELS") \
        else app_home() / "models"
    d.mkdir(parents=True, exist_ok=True)
    return d


def settings_file() -> Path:
    """settings.json: in the data folder, or CBL_STEMS_SETTINGS (the packaged app's own folder)."""
    if os.environ.get("CBL_STEMS_SETTINGS"):
        return Path(os.environ["CBL_STEMS_SETTINGS"]).expanduser()
    return app_home() / "settings.json"


def packaged() -> bool:
    """Started by the Mac app / Windows launcher (packaging/launcher.py) rather than `uv run`."""
    return os.environ.get("CBL_STEMS_PACKAGED") == "1"


def no_window() -> dict:
    """subprocess options so a helper program (ffmpeg, the lyrics process) doesn't
    pop up a console window on Windows when the app runs without one."""
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def ffmpeg(name: str = "ffmpeg") -> str | None:
    """ffmpeg (or ffprobe) from the PATH, else the copy that comes with imageio-ffmpeg
    (so the packaged app opens MP3/M4A/video with nothing else installed)."""
    found = shutil.which(name)
    if found or name != "ffmpeg":
        return found
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None
