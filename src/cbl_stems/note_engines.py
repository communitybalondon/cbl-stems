"""Note engines: the models that find a stem's notes for the piano roll (M7).

Several are kept side by side, like the chord finders: each stem of a song can have notes
from more than one engine, and the song remembers which one to show (notes.py).

- "basic_pitch": Spotify's Basic Pitch (notes.py), small, any instrument, the default.
- "transkun":    Transkun 2.0 (Yujia Yan, MIT): piano only. Trained on solo grand piano
                 (MAESTRO). On O Come All Ye Faithful's piano stem 93% of its note starts
                 sat on an onset in the audio (Basic Pitch 66%), with half as many notes.
- "muscriptor-small" / "muscriptor-medium": MuScriptor (Kyutai x Mirelo; code MIT, weights
                 CC BY-NC 4.0): trained on real recordings of many instruments; told which
                 instruments to expect per stem. Gated on Hugging Face: accept the licence on
                 the model pages and log in once (`uvx hf auth login`); the files then sit in
                 Hugging Face's cache and are found there.

Every engine returns [[start, end, pitch, velocity 0..1], ...] in the stem's time, sorted.
The same per-stem clean-up as Basic Pitch is applied (one note at a time for bass and
vocals, sung notes joined for vocals), so the comparison is fair.
"""

from __future__ import annotations

import re
import time
import warnings
import zipfile
from pathlib import Path
from typing import Callable

import numpy as np

from . import downloads, paths

ALL = None  # an engine for every pitched stem

ENGINES: dict[str, dict] = {
    "basic_pitch": {
        "name": "Basic Pitch",
        "stems": ALL,
        "about": "Spotify's small all-round model. Works on any instrument; busy on piano and guitar.",
        "size_mb": 0,
    },
    "transkun": {
        "name": "Transkun",
        "stems": ["piano"],
        "about": "Piano only. State of the art on grand-piano recordings; much cleaner than Basic Pitch "
                 "on the piano stems tried so far.",
        "size_mb": 51,
    },
    "muscriptor-small": {
        "name": "MuScriptor (small)",
        "stems": ALL,
        "about": "Trained on real band recordings; told which instrument to expect. Fast on the Mac's GPU.",
        "size_mb": 412,
    },
    "muscriptor-medium": {
        "name": "MuScriptor (medium)",
        "stems": ALL,
        "about": "The larger MuScriptor: often cleaner than small, slower. Can get stuck on bass "
                 "(those stretches are left out).",
        "size_mb": 1228,
    },
}
DEFAULT = "basic_pitch"   # the fallback: runs everywhere, nothing to download
# What "Find notes" uses for each stem (owner, 21 Dec 2026: MuScriptor medium sounded best on piano,
# guitar, bass and vocals; it finds almost nothing in "other"). If it can't run on a computer
# (no Hugging Face access, offline, an error), that stem falls back to Basic Pitch.
STEM_DEFAULTS = {"piano": "muscriptor-medium", "guitar": "muscriptor-medium",
                 "bass": "muscriptor-medium", "vocals": "muscriptor-medium"}


def default_for(stem: str) -> str:
    return STEM_DEFAULTS.get(stem, DEFAULT)

# MuScriptor's instrument groups per stem (None: let it decide).
MUSCRIPTOR_INSTRUMENTS: dict[str, list[str] | None] = {
    "piano": ["acoustic_piano", "electric_piano"],
    "bass": ["electric_bass", "acoustic_bass"],
    "guitar": ["acoustic_guitar", "clean_electric_guitar", "distorted_electric_guitar"],
    "vocals": ["voice"],
    "other": None,
}
MUSCRIPTOR_REVISIONS = {   # pinned Hugging Face commits (the owner's downloads, 20 Dec 2026)
    "small": "8c127f603b807520fa465c838e9bfee8a91ada4e",
    "medium": "f32236969308476e01fd3aae67357de5feb05a2d",
}

TRANSKUN_WHEEL = ("https://files.pythonhosted.org/packages/a2/1f/1e04ac0f04583d593ecca935270401404ad45e88c9db7b"
                  "249b67bde20a1b/transkun-2.0.1-py3-none-any.whl")
TRANSKUN_WHEEL_SHA = "7d7f5bf88b0d21f7da0415b089cff3bcbcbdda04e1a3c9719964947942c859fe"
TRANSKUN_WEIGHTS_SHA = "50a80010effc2a59ffcd068a95cd2b29bd7f23a27a3515bc3ccd209c89a3d44c"


def for_stem(stem: str) -> list[str]:
    return [e for e, info in ENGINES.items() if info["stems"] is ALL or stem in info["stems"]]


def weights_dir() -> Path:
    return paths.models_dir() / "notes"


# --- readiness (shown in the piano roll's engine menu) --------------------------------------
def ready(engine: str) -> bool:
    """True if the engine can run without downloading anything."""
    if engine == "basic_pitch":
        return True
    if engine == "transkun":
        return (weights_dir() / "transkun" / "2.0.pt").is_file()
    if engine.startswith("muscriptor-"):
        return _muscriptor_cached(engine.split("-", 1)[1]) is not None
    return False


def _muscriptor_cached(size: str) -> Path | None:
    try:
        from huggingface_hub import try_to_load_from_cache
    except ImportError:
        return None
    found = try_to_load_from_cache(f"MuScriptor/muscriptor-{size}", "model.safetensors",
                                   revision=MUSCRIPTOR_REVISIONS[size])
    return Path(found) if isinstance(found, str) else None


# --- Transkun -------------------------------------------------------------------------------
def transkun_weights(log: Callable[[str], None] = print, should_cancel: Callable[[], bool] | None = None) -> Path:
    """The 2.0 weights, taken out of Transkun's PyPI wheel (downloaded once, SHA-256 checked)."""
    target = weights_dir() / "transkun" / "2.0.pt"
    if target.is_file() and downloads.sha256_of(target) == TRANSKUN_WEIGHTS_SHA:
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    wheel = target.parent / "transkun-2.0.1-py3-none-any.whl"
    log("Downloading the Transkun piano model (51 MB, only once)")
    downloads.download_url(TRANSKUN_WHEEL, wheel, progress=lambda *a: None, should_cancel=should_cancel)
    if downloads.sha256_of(wheel) != TRANSKUN_WHEEL_SHA:
        wheel.unlink(missing_ok=True)
        raise RuntimeError("The Transkun model didn't download correctly. Try again.")
    with zipfile.ZipFile(wheel) as z, z.open("transkun/pretrained/2.0.pt") as src:
        target.write_bytes(src.read())
    wheel.unlink(missing_ok=True)
    if downloads.sha256_of(target) != TRANSKUN_WEIGHTS_SHA:
        target.unlink(missing_ok=True)
        raise RuntimeError("The Transkun model in the download isn't the expected one.")
    return target


def transkun(stereo: np.ndarray, sr: int, device, log: Callable[[str], None] = print,
             should_cancel: Callable[[], bool] | None = None) -> list[list[float]]:
    """stereo: (2, samples) at 44100 Hz."""
    import json

    import torch

    from .note_models.transkun.ModelTransformer import TransKun

    weights = transkun_weights(log, should_cancel)
    conf_json = json.loads((Path(__file__).parent / "note_models" / "transkun" / "2.0.conf").read_text())
    conf = TransKun.Config()
    conf.__dict__.update(conf_json["Model"]["config"])
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # its torch.jit.script / checkpoint warnings
        model = TransKun(conf=conf)
        ckpt = torch.load(weights, map_location="cpu", weights_only=True)
        model.load_state_dict(ckpt.get("best_state_dict", ckpt.get("state_dict")), strict=False)
        model.eval()

        def run(dev):
            m = model.to(dev)
            x = torch.from_numpy(np.ascontiguousarray(stereo.T, dtype=np.float32)).to(dev)
            with torch.no_grad():
                return m.transcribe(x, discardSecondHalf=False)

        try:
            found = run(device)
        except (RuntimeError, NotImplementedError, TypeError) as e:   # e.g. an op the Mac's GPU lacks
            if getattr(device, "type", "cpu") == "cpu":
                raise
            log(f"Transkun on the CPU instead ({type(e).__name__} on {device.type})")
            found = run(torch.device("cpu"))
    out = [[round(float(n.start), 3), round(float(n.end), 3), int(n.pitch), round(min(1.0, n.velocity / 127), 3)]
           for n in found if 21 <= n.pitch <= 108 and n.end > n.start]
    return sorted(out, key=lambda n: (n[0], n[2]))


# --- MuScriptor -----------------------------------------------------------------------------
_EOS = re.compile(r"chunk (\d+) \(seek=([\d.]+)s\) did not emit EOS")


def muscriptor(stereo: np.ndarray, sr: int, stem: str, size: str, device,
               log: Callable[[str], None] = print, progress: Callable[[float], None] | None = None,
               should_cancel: Callable[[], bool] | None = None) -> list[list[float]]:
    import torch

    from .note_models.muscriptor.events import NoteEndEvent, ProgressEvent
    from .note_models.muscriptor.transcription_model import TranscriptionModel

    weights = _muscriptor_weights(size, log)
    model = TranscriptionModel.load_model(str(weights), device=device)  # fp16 on MPS, fp32 elsewhere
    x = torch.from_numpy(np.ascontiguousarray(stereo, dtype=np.float32))
    notes, stuck = [], []
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        for ev in model.transcribe((x, sr), instruments=MUSCRIPTOR_INSTRUMENTS.get(stem)):
            if should_cancel and should_cancel():
                from .separate import Cancelled
                raise Cancelled()
            if isinstance(ev, NoteEndEvent):
                s = ev.start_event
                if ev.end_time > s.start_time:
                    notes.append([round(float(s.start_time), 3), round(float(ev.end_time), 3), int(s.pitch), 0.8])
            elif isinstance(ev, ProgressEvent) and progress and ev.total:
                progress(ev.completed / ev.total)
        stuck = [float(m.group(2)) for w in caught if (m := _EOS.search(str(w.message)))]
    if stuck:
        log(f"MuScriptor got stuck on {len(stuck)} stretch(es); those are left out")
    return drop_stuck(notes, stuck)


def drop_stuck(notes: list[list[float]], stuck_starts: list[float], chunk: float = 5.0) -> list[list[float]]:
    """A chunk that ran out of room without finishing is nonsense (seen on bass: notes in
    every key): leave out the notes that start in those 5-second stretches."""
    keep = [n for n in notes if not any(t <= n[0] < t + chunk for t in stuck_starts)]
    return sorted(keep, key=lambda n: (n[0], n[2]))


def _muscriptor_weights(size: str, log: Callable[[str], None]) -> Path:
    cached = _muscriptor_cached(size)
    if cached:
        return cached
    try:
        from huggingface_hub import hf_hub_download
        from huggingface_hub.errors import GatedRepoError, RepositoryNotFoundError
    except ImportError as e:  # pragma: no cover - it comes with faster-whisper
        raise RuntimeError("MuScriptor needs the huggingface_hub package.") from e
    repo = f"MuScriptor/muscriptor-{size}"
    log(f"Downloading MuScriptor {size} ({ENGINES['muscriptor-' + size]['size_mb']} MB, only once)")
    try:
        hf_hub_download(repo, "config.json", revision=MUSCRIPTOR_REVISIONS[size])
        return Path(hf_hub_download(repo, "model.safetensors", revision=MUSCRIPTOR_REVISIONS[size]))
    except (GatedRepoError, RepositoryNotFoundError) as e:
        raise RuntimeError(
            f"MuScriptor's weights need a Hugging Face login: accept the licence at "
            f"https://huggingface.co/{repo}, then run `uvx hf auth login` in Terminal once.") from e


# --- one engine on one stem ------------------------------------------------------------------
def find(engine: str, stem: str, audio_file: Path, device, *, log: Callable[[str], None] = print,
         progress: Callable[[float], None] | None = None,
         should_cancel: Callable[[], bool] | None = None) -> tuple[list[list[float]], dict]:
    """Notes of one stem from a non-Basic-Pitch engine: (raw notes, info for the notes file).
    notes.transcribe then applies the stem's clean-up."""
    from . import audio_io

    if engine not in ENGINES or engine == "basic_pitch":
        raise ValueError(f"Unknown note engine '{engine}'.")
    if engine not in for_stem(stem):
        raise ValueError(f"{ENGINES[engine]['name']} doesn't do {stem}.")
    t0 = time.perf_counter()
    if engine == "transkun":
        stereo = audio_io.load(audio_file, 44100, 2)
        notes = transkun(stereo, 44100, device, log, should_cancel)
    else:
        stereo = audio_io.load(audio_file, 44100, 2)
        notes = muscriptor(stereo, 44100, stem, engine.split("-", 1)[1], device, log, progress, should_cancel)
    return notes, {"method": ENGINES[engine]["name"], "seconds": round(time.perf_counter() - t0, 1)}
