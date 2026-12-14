"""App settings chosen in the browser (Models > Settings), saved in <data>/settings.json."""

from __future__ import annotations

import json
from pathlib import Path

from . import paths

DEFAULTS = {
    "device": "auto",   # auto, cuda, mps or cpu: used for separations unless a job says otherwise
}


def _path() -> Path:
    return paths.app_home() / "settings.json"


def load() -> dict:
    data = dict(DEFAULTS)
    try:
        saved = json.loads(_path().read_text(encoding="utf-8"))
        data.update({k: v for k, v in saved.items() if k in DEFAULTS})
    except (OSError, ValueError):
        pass
    return data


def save(changes: dict) -> dict:
    data = load()
    for k, v in changes.items():
        if k not in DEFAULTS:
            raise ValueError(f"Unknown setting '{k}'")
        data[k] = v
    _path().parent.mkdir(parents=True, exist_ok=True)
    _path().write_text(json.dumps(data, indent=2), encoding="utf-8")
    return data
