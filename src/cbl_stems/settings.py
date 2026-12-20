"""App settings chosen in the browser (Models > Settings, the Welcome page), saved in
settings.json (paths.settings_file()). The packaged app's launcher also reads "library"
from it, to know which songs folder to start with."""

from __future__ import annotations

import json
from pathlib import Path

from . import paths

DEFAULTS = {
    "device": "auto",       # auto, cuda, mps or cpu: used for separations unless a job says otherwise
    "library": "",          # packaged app: the songs folder ("" = Documents/CBL Stems); used after a restart
    "welcome_done": False,  # packaged app: the Welcome page has been through
    "app_window": True,     # packaged app: open in its own window (Chrome/Edge app mode) rather than a tab
    "keep_tone": True,      # player: formant compensation on key changes (keeps voices' natural colour)
    "drums_keep_pitch": True,  # player: key changes leave the drums at their own pitch
    "hq_pitch": False,
    "seen_version": "",     # packaged app: the version whose "updated: what's new" note has been read      # key changes also rendered with Rubber Band R3 (pitch_hq.py); off by default
}


def _path() -> Path:
    return paths.settings_file()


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
