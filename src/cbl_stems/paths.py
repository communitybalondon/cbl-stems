"""Where things live on disk."""

import os
from pathlib import Path

# Repo root (…/cbl-stems). Fine for now; M5 packaging will revisit this.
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
    d = app_home() / "models"
    d.mkdir(parents=True, exist_ok=True)
    return d
