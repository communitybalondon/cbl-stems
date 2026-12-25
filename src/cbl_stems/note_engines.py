"""Note engines: the models that find a stem's notes for the piano roll (M7).

Several are kept side by side, like the chord finders: each stem of a song can have notes
from more than one engine, and the song remembers which one to show (notes.py).

- "basic_pitch": Spotify's Basic Pitch (notes.py), small, any instrument, the default.
- "transkun":    Transkun 2.0 (Yujia Yan, MIT): piano only. Trained on solo grand piano
                 (MAESTRO). On O Come All Ye Faithful's piano stem 93% of its note starts
                 sat on an onset in the audio (Basic Pitch 66%), with half as many notes.
- "bytedance":   ByteDance's high-resolution piano transcription (Kong et al. 2020; code MIT,
                 weights CC BY 4.0): piano only, an older network than Transkun.
- "aria-amt":    Aria-AMT (EleutherAI; code Apache 2.0, weights CC BY-NC-SA 4.0): piano only,
                 writes notes down like a language model; trained on many kinds of recordings.
- "muscriptor-small" / "-medium" / "-large": MuScriptor (Kyutai x Mirelo; code MIT, weights
                 CC BY-NC 4.0): trained on real recordings of many instruments; told which
                 instruments to expect per stem. Gated on Hugging Face: accept the licence on
                 the model pages and log in once (`uvx hf auth login`); the files then sit in
                 Hugging Face's cache and are found there.

Every engine returns [[start, end, pitch, velocity 0..1], ...] in the stem's time, sorted.
The same per-stem clean-up as Basic Pitch is applied (one note at a time for bass and
vocals, sung notes joined for vocals), so the comparison is fair.
"""

from __future__ import annotations

import contextlib
import re
import time
import warnings
import zipfile
from pathlib import Path
from typing import Callable

import numpy as np

from . import downloads, library, paths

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
    "bytedance": {
        "name": "ByteDance",
        "stems": ["piano"],
        "about": "Piano only. The older standard for grand-piano recordings.",
        "size_mb": 172,
    },
    "aria-amt": {
        "name": "Aria-AMT",
        "stems": ["piano"],
        "about": "Piano only, trained on many kinds of piano recordings. Notes are held for as long as they ring "
                 "(pedal included), so they look longer.",
        "size_mb": 447,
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
    "muscriptor-large": {
        "name": "MuScriptor (large)",
        "stems": ALL,
        "about": "The biggest MuScriptor, several times slower than medium. Accept its conditions on its own Hugging "
                 "Face page first. Needs a graphics card or an Apple chip: far too slow without.",
        "size_mb": 5466,
    },
}
DEFAULT = "basic_pitch"   # the fallback: runs everywhere, nothing to download
# What "Find notes" uses for each stem (owner, 21 Dec 2026: MuScriptor medium sounded best on piano,
# guitar, bass and vocals; it finds almost nothing in "other"). If it can't run on a computer
# (no Hugging Face access, offline, an error), that stem falls back to Basic Pitch.
STEM_DEFAULTS = {"piano": "muscriptor-medium", "guitar": "muscriptor-medium",
                 "bass": "muscriptor-medium", "vocals": "muscriptor-medium"}


def default_for(stem: str) -> str:
    return STEM_DEFAULTS.get(library.kind_of(stem), DEFAULT)

# MuScriptor's instrument groups per stem (None: let it decide).
MUSCRIPTOR_INSTRUMENTS: dict[str, list[str] | None] = {
    "piano": ["acoustic_piano", "electric_piano"],
    "bass": ["electric_bass", "acoustic_bass"],
    "guitar": ["acoustic_guitar", "clean_electric_guitar", "distorted_electric_guitar"],
    "vocals": ["voice"],
    "other": None,
    "electric-guitar": ["clean_electric_guitar", "distorted_electric_guitar"],
    "acoustic-guitar": ["acoustic_guitar"],
    "keys-piano": ["acoustic_piano"],
    "keys-electric-piano": ["electric_piano"],
}
# The exact weight files (from the owner's Hugging Face downloads, 21 Dec 2026), so a copy shared in
# the church (Models > Note engines > Add from a file) is checked before it's used.
MUSCRIPTOR_FILES = {
    "small": {"sha256": "bbd482c786b895cf7d8f44185073d951adae2ebb8a66f82ca84cd1f84569549c", "bytes": 411888600,
              "config": {"model_type": "muscriptor", "variant": "small", "dim": 768, "num_heads": 12,
                         "num_layers": 14, "card": 1393}},
    "medium": {"sha256": "ac80adbdf85d87231735fd948af7013441c0afced316c4e9067fd5d8a7fb97ec", "bytes": 1228144472,
               "config": {"model_type": "muscriptor", "variant": "medium", "dim": 1024, "num_heads": 16,
                          "num_layers": 24, "card": 1395}},
    # (from Hugging Face's public file list, 25 Dec 2026)
    "large": {"sha256": "ac4eb6ea87dfc26b6ca6b954c6b967ab87ad4c7d08e078b25214f13ed051f397", "bytes": 5465642136,
              "config": {"model_type": "muscriptor", "variant": "large", "dim": 1536, "num_heads": 24,
                         "num_layers": 48, "card": 1395}},
}
MUSCRIPTOR_PAGE = "https://huggingface.co/MuScriptor/muscriptor-{size}"
# What each person agrees to (the Hugging Face page's conditions, in short; full text on that page).
MUSCRIPTOR_CONDITIONS = [
    "The weights are for non-commercial use (CC BY-NC 4.0), provided mainly for research.",
    "They come as they are, without any warranty.",
    "Only transcribe music you have the rights to (for example songs your church is licensed to use).",
    "You are responsible for your use, and agree to hold Mirelo and Kyutai harmless for it.",
]
MUSCRIPTOR_REVISIONS = {   # pinned Hugging Face commits (the owner's downloads, 20 Dec 2026)
    "small": "8c127f603b807520fa465c838e9bfee8a91ada4e",
    "medium": "f32236969308476e01fd3aae67357de5feb05a2d",
    "large": "8809fdfbed2affa7ade94a7059e746e3880720e7",
}

BYTEDANCE_URL = ("https://zenodo.org/records/4034264/files/"
                 "CRNN_note_F1%3D0.9677_pedal_F1%3D0.9186.pth?download=1")
BYTEDANCE_MD5 = "22b961b77c1878239fec963362097045"      # as published on Zenodo
ARIA_URL = ("https://huggingface.co/datasets/loubb/aria-midi/resolve/d971117a700627ea99e2f806a2f206ecb026eeee/"
            "piano-medium-double-1.0.safetensors")
ARIA_SHA = "089d3129dbe93246aeda55efe668c8a48af08afaf9dd15c64cef0a07c0fb30a4"

TRANSKUN_WHEEL = ("https://files.pythonhosted.org/packages/a2/1f/1e04ac0f04583d593ecca935270401404ad45e88c9db7b"
                  "249b67bde20a1b/transkun-2.0.1-py3-none-any.whl")
TRANSKUN_WHEEL_SHA = "7d7f5bf88b0d21f7da0415b089cff3bcbcbdda04e1a3c9719964947942c859fe"
TRANSKUN_WEIGHTS_SHA = "50a80010effc2a59ffcd068a95cd2b29bd7f23a27a3515bc3ccd209c89a3d44c"


def for_stem(stem: str) -> list[str]:
    kind = library.kind_of(stem)   # (an electric piano split from the keys counts as a piano)
    return [e for e, info in ENGINES.items() if info["stems"] is ALL or kind in info["stems"]]


def weights_dir() -> Path:
    return paths.models_dir() / "notes"


# --- readiness (shown in the piano roll's engine menu) --------------------------------------
def ready(engine: str) -> bool:
    """True if the engine can run without downloading anything."""
    if engine == "basic_pitch":
        return True
    if engine == "transkun":
        return (weights_dir() / "transkun" / "2.0.pt").is_file()
    if engine in PIANO_FILES:
        return (weights_dir() / PIANO_FILES[engine][0]).is_file()
    if engine.startswith("muscriptor-"):
        return _muscriptor_cached(engine.split("-", 1)[1]) is not None
    return False


def _muscriptor_local(size: str) -> Path | None:
    """A copy added from a file (checked when it was added)."""
    d = weights_dir() / f"muscriptor-{size}"
    w = d / "model.safetensors"
    return w if w.is_file() and (d / "config.json").is_file() and (d / "checked").is_file() else None


def _muscriptor_cached(size: str) -> Path | None:
    local = _muscriptor_local(size)
    if local:
        return local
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


# --- ByteDance and Aria-AMT (piano) ---------------------------------------------------------
# engine: (file under weights_dir, link, checksum: "md5:..." or "sha256:...")
PIANO_FILES = {
    "bytedance": ("bytedance/note_pedal.pth", BYTEDANCE_URL, f"md5:{BYTEDANCE_MD5}"),
    "aria-amt": ("aria-amt/piano-medium-double-1.0.safetensors", ARIA_URL, f"sha256:{ARIA_SHA}"),
}


def _checksum(path: Path, kind: str) -> str:
    import hashlib

    h = hashlib.new(kind)
    with open(path, "rb") as f:
        while block := f.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def piano_weights(engine: str, log: Callable[[str], None] = print,
                  should_cancel: Callable[[], bool] | None = None) -> Path:
    """The engine's weights, downloaded once and checked."""
    name, url, checksum = PIANO_FILES[engine]
    kind, wanted = checksum.split(":")
    target = weights_dir() / name
    if target.is_file():
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    label, size = ENGINES[engine]["name"], ENGINES[engine]["size_mb"]
    log(f"Downloading {label} ({size} MB, only once)")
    shown = [0]

    def progress(done: int, total: int | None, _name: str) -> None:
        if done - shown[0] > 5e6:
            shown[0] = done
            log(f"Downloading {label} ({done / 1e6:.0f} of {size} MB, only once)")

    new = target.with_name(target.name + ".new")      # it only gets its real name once it's checked
    try:
        downloads.download_url(url, new, progress, should_cancel)
    except OSError as e:     # (includes urllib's errors)
        raise RuntimeError(f"Couldn't download {label}: {e}") from e
    if _checksum(new, kind) != wanted:
        new.unlink(missing_ok=True)
        raise RuntimeError(f"{label} didn't download correctly. Try again.")
    new.replace(target)
    return target


def piano_model(engine: str, mono: np.ndarray, device, log: Callable[[str], None] = print,
                progress: Callable[[float], None] | None = None,
                should_cancel: Callable[[], bool] | None = None) -> list[list[float]]:
    """ByteDance or Aria-AMT on a piano stem. mono: float audio at 16 kHz."""
    import torch

    from .separate import Cancelled

    if engine == "bytedance":
        from .note_models.bytedance import transcribe as net
    else:
        from .note_models.aria_amt import transcribe as net

    weights = piano_weights(engine, log, should_cancel)
    log(f"Finding the notes with {ENGINES[engine]['name']}")

    def stop() -> None:
        if should_cancel and should_cancel():
            raise Cancelled()

    def run(dev) -> list[list[float]]:
        model = net.load(weights, dev)
        if engine == "bytedance":
            return net.notes_from(*net.outputs(model, mono, dev, progress, stop))
        return net.transcribe(model, mono, dev, progress, stop)

    try:
        found = run(device)
    except (RuntimeError, NotImplementedError, TypeError) as e:      # e.g. something the Mac's GPU lacks
        if getattr(device, "type", "cpu") == "cpu":
            raise
        log(f"{ENGINES[engine]['name']} on the CPU instead ({type(e).__name__} on {device.type})")
        found = run(torch.device("cpu"))
    out = [[round(max(0.0, s), 3), round(e, 3), int(p), round(min(1.0, v), 3)] for s, e, p, v in found if e > s]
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
    if size == "large":    # half precision on every GPU, loaded weight by weight, so it fits on 8 GB cards
        gpu = getattr(device, "type", "cpu") != "cpu"
        model = TranscriptionModel.load_model(str(weights), device=device, lean=True,
                                              dtype=torch.float16 if gpu else torch.float32)
    else:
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
        with _watch_download(repo, size, log):
            return Path(hf_hub_download(repo, "model.safetensors", revision=MUSCRIPTOR_REVISIONS[size]))
    except (GatedRepoError, RepositoryNotFoundError) as e:
        raise RuntimeError(
            f"MuScriptor's weights need a Hugging Face sign-in: in Models > Note engines, accept the conditions "
            f"at https://huggingface.co/{repo} and paste an access token, or add the file shared in the church folder.") from e


@contextlib.contextmanager
def _watch_download(repo: str, size: str, log: Callable[[str], None]):
    """hf_hub_download says nothing while it works: report how big its unfinished file is by now."""
    import threading

    from huggingface_hub.constants import HF_HUB_CACHE

    blobs = Path(HF_HUB_CACHE) / ("models--" + repo.replace("/", "--")) / "blobs"
    total = ENGINES[f"muscriptor-{size}"]["size_mb"]
    done = threading.Event()

    def look() -> None:
        while not done.wait(2):
            try:
                mb = max((f.stat().st_size for f in blobs.glob("*.incomplete")), default=0) / 1e6
            except OSError:
                continue
            if mb > 1:
                log(f"Downloading MuScriptor {size} ({mb:.0f} of {total} MB, only once)")

    thread = threading.Thread(target=look, daemon=True)
    thread.start()
    try:
        yield
    finally:
        done.set()
        thread.join()


def add_muscriptor_file(source, name: str = "") -> str:
    """Install a MuScriptor weights file (e.g. from the church's shared folder): which size it is
    is told by its SHA-256. `source` is a file object (read in chunks). Returns the size."""
    import hashlib
    import json
    import shutil

    weights_dir().mkdir(parents=True, exist_ok=True)
    tmp = weights_dir() / ".muscriptor-upload.part"
    h = hashlib.sha256()
    total = 0
    with open(tmp, "wb") as out:
        while chunk := source.read(4 << 20):
            h.update(chunk)
            total += len(chunk)
            out.write(chunk)
    size = next((s for s, f in MUSCRIPTOR_FILES.items() if f["sha256"] == h.hexdigest() and f["bytes"] == total), None)
    if size is None:
        tmp.unlink(missing_ok=True)
        raise ValueError(f"{name or 'That file'} isn't MuScriptor small, medium or large (it doesn't match their checksums). "
                         "Use the model.safetensors file shared in the church folder.")
    d = weights_dir() / f"muscriptor-{size}"
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    tmp.replace(d / "model.safetensors")
    (d / "config.json").write_text(json.dumps(MUSCRIPTOR_FILES[size]["config"]), encoding="utf-8")
    (d / "checked").write_text(h.hexdigest(), encoding="utf-8")
    return size


def hf_status() -> dict:
    """Is this computer signed in to Hugging Face (a saved token), and as whom."""
    try:
        from huggingface_hub import get_token
    except ImportError:
        return {"signed_in": False}
    return {"signed_in": bool(get_token())}


def save_hf_token(token: str) -> dict:
    """Check a Hugging Face access token, save it like `hf auth login` does, and say which
    MuScriptor sizes it can download (each needs its conditions accepted on Hugging Face)."""
    from huggingface_hub import HfApi, login
    from huggingface_hub.errors import GatedRepoError, HfHubHTTPError, RepositoryNotFoundError

    token = token.strip()
    if not token.startswith("hf_"):
        raise ValueError("That doesn't look like a Hugging Face access token (they start with hf_).")
    api = HfApi(token=token)
    try:
        user = api.whoami()["name"]
    except HfHubHTTPError as e:
        raise ValueError("Hugging Face didn't accept that token. Make a new one (Read access) and paste it again.") from e
    login(token=token, add_to_git_credential=False, skip_if_logged_in=False)
    access = {}
    for size in MUSCRIPTOR_FILES:
        try:
            api.auth_check(f"MuScriptor/muscriptor-{size}")
            access[size] = True
        except (GatedRepoError, RepositoryNotFoundError):
            access[size] = False
    return {"signed_in": True, "user": user, "access": access}


def gated_info() -> list[dict]:
    """The MuScriptor sizes: ready here or not, and how to get them (Models > Note engines)."""
    return [{"id": f"muscriptor-{s}", "name": ENGINES[f"muscriptor-{s}"]["name"], "size_mb": ENGINES[f"muscriptor-{s}"]["size_mb"],
             "ready": ready(f"muscriptor-{s}"), "from_file": _muscriptor_local(s) is not None,
             "page": MUSCRIPTOR_PAGE.format(size=s)} for s in MUSCRIPTOR_FILES]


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
    elif engine in PIANO_FILES:
        notes = piano_model(engine, audio_io.load(audio_file, 16000, 1)[0], device, log, progress, should_cancel)
    else:
        stereo = audio_io.load(audio_file, 44100, 2)
        notes = muscriptor(stereo, 44100, stem, engine.split("-", 1)[1], device, log, progress, should_cancel)
    return notes, {"method": ENGINES[engine]["name"], "seconds": round(time.perf_counter() - t0, 1)}
