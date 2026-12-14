"""The model manager behind the Models screen: status, delete, check, and adding
your own models (from files on your computer or from download links).

Adding a model needs no code: any model type that vendor/msst can build works.
The new model is test-loaded (in safe mode unless you tick "trusted") before it
is saved to registry.local.yaml, so a wrong file or model type is caught at once.
"""

from __future__ import annotations

import re
import secrets
import shutil
import urllib.parse
from pathlib import Path
from typing import Callable

from . import downloads, msst_bridge, paths, registry
from .library import slugify
from .registry import ModelEntry, ModelFile

CONFIG_SUFFIXES = (".yaml", ".yml")
CHECKPOINT_SUFFIXES = (".ckpt", ".pth", ".pt", ".th", ".bin", ".safetensors")


# --- status --------------------------------------------------------------------------------
def _mb(path: Path) -> float:
    return path.stat().st_size / 1e6 if path.is_file() else 0.0


def status(entry: ModelEntry, reg: registry.Registry) -> dict:
    folder = entry.folder()
    partial = sum(_mb(p) for p in folder.glob("*.part")) if folder.is_dir() else 0.0
    return {
        "id": entry.id,
        "name": entry.name,
        "architecture": entry.architecture,
        "stems": entry.stems,
        "size_mb": entry.size_mb,
        "license": entry.license,
        "notes": entry.notes,
        "source": entry.source,                     # "builtin" or "local" (added by you)
        "builtin": entry.id in reg.builtin_ids,
        "installed": entry.is_installed(),
        "default": entry.id == reg.default_id,
        "trusted_pickle": entry.trusted_pickle,
        "can_download": bool(entry.checkpoint.urls and entry.config.urls),
        "disk_mb": round(sum(_mb(p) for _, p in entry.files()), 1),
        "partial_mb": round(partial, 1),            # a download that was stopped (carries on next time)
        "folder": str(folder),
        "files": [mf.file for mf, _ in entry.files()],
    }


def model_list() -> dict:
    reg = registry.load()
    return {
        "default": reg.default_id,
        "models": [status(m, reg) for m in reg.models.values()],
        "architectures": msst_bridge.architectures(),
        "models_folder": str(paths.models_dir()),
    }


# --- check / delete ------------------------------------------------------------------------
def verify(model_id: str) -> dict:
    """Re-hash the model's files and compare with what they should be."""
    entry = registry.load().get(model_id)
    files = []
    for mf, path in entry.files():
        if not path.is_file():
            files.append({"file": mf.file, "ok": False, "missing": True})
            continue
        ok, actual, expected = downloads.check(entry, mf, path)
        files.append({"file": mf.file, "ok": ok, "actual": actual, "expected": expected})
    return {"ok": all(f["ok"] for f in files), "files": files}


def delete(model_id: str) -> dict:
    """Delete a model's files. Your own models also leave the list; built-in ones stay
    in it as "not downloaded". Songs separated with it keep their stems."""
    reg = registry.load()
    entry = reg.get(model_id)
    freed = 0.0
    folder = entry.folder()
    if folder.is_dir() and folder.resolve().parent == paths.models_dir().resolve():
        freed = sum(_mb(p) for p in folder.rglob("*") if p.is_file())
        shutil.rmtree(folder)
    registry.forget_checksums(model_id)
    removed = registry.remove_local(model_id) if entry.source == "local" else False
    return {"freed_mb": round(freed, 1), "removed_from_list": removed and model_id not in registry.load().models}


# --- adding a model ------------------------------------------------------------------------
def _incoming(token: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{16}", token):
        raise ValueError("Bad upload token.")
    d = paths.models_dir() / ".incoming" / token
    d.mkdir(parents=True, exist_ok=True)
    return d


def new_token() -> str:
    return secrets.token_hex(8)


def safe_file_name(name: str) -> str:
    name = Path(name.replace("\\", "/")).name.strip()
    if not name or name.startswith(".") or name in ("registry.local.yaml", "checksums.json"):
        raise ValueError(f"Can't use '{name}' as a model file name.")
    return name


def kind_of(name: str) -> str:
    low = name.lower()
    if low.endswith(CONFIG_SUFFIXES):
        return "config"
    if low.endswith(CHECKPOINT_SUFFIXES):
        return "checkpoint"
    raise ValueError(f"{name}: expected a model file (.ckpt, .pth, .th, .safetensors...) or its config (.yaml).")


def save_upload(token: str, name: str, stream) -> Path:
    """Store an uploaded model file (streamed) until the model is added."""
    dest = _incoming(token) / safe_file_name(name)
    with open(dest, "wb") as out:
        shutil.copyfileobj(stream, out, length=1024 * 1024)
    return dest


def normalise_url(url: str) -> str:
    """Hugging Face page links (/blob/) become direct downloads (/resolve/)."""
    url = url.strip()
    if not url.startswith(("https://", "http://")):
        raise ValueError("A download link must start with https://")
    u = urllib.parse.urlparse(url)
    if u.netloc.endswith("huggingface.co") and "/blob/" in u.path:
        url = url.replace("/blob/", "/resolve/", 1)
    if u.netloc == "github.com" and "/blob/" in u.path:
        url = url.replace("/blob/", "/raw/", 1)
    return url


def file_name_from_url(url: str) -> str:
    return safe_file_name(urllib.parse.unquote(urllib.parse.urlparse(url).path.rsplit("/", 1)[-1]))


def inspect_config(path: Path) -> dict:
    """What the app can tell from a .yaml: the likely model type and the stems."""
    data = msst_bridge.read_config_yaml(path)
    stems = msst_bridge.stems_in_config(data)
    if not stems:
        raise ValueError(f"{path.name} has no list of stems (training: instruments). Is it a separation model's config?")
    return {"file": path.name, "architecture": msst_bridge.guess_architecture(data, path.name), "stems": stems}


def fetch_config(token: str, url: str) -> dict:
    """Download a config from a link (small) and inspect it."""
    url = normalise_url(url)
    name = file_name_from_url(url)
    if kind_of(name) != "config":
        raise ValueError("That link isn't a .yaml config file.")
    dest = _incoming(token) / name
    downloads.download_url(url, dest, progress=lambda *a: None)
    return {**inspect_config(dest), "url": url}


def new_id(name: str, reg: registry.Registry) -> str:
    base = slugify(name) or "model"
    mid, n = base, 2
    while mid in reg.models:
        mid, n = f"{base}-{n}", n + 1
    return mid


def add_model(req: dict, progress: Callable[[float], None], should_cancel: Callable[[], bool],
              log: Callable[[str], None]) -> str:
    """Do the work of "Add model" (runs as a job): fetch/move the files, test-load, save.

    req: name, architecture, token, config {file, url?}, checkpoint {file?, url?},
         trusted_pickle, license, notes
    """
    reg = registry.load()
    name = (req.get("name") or "").strip()
    if not name:
        raise ValueError("Give the model a name.")
    arch = req.get("architecture") or ""
    if arch not in {a["id"] for a in msst_bridge.architectures()}:
        raise ValueError(f"Unknown model type '{arch}'.")
    incoming = _incoming(req["token"])
    cfg_req, ckpt_req = req.get("config") or {}, req.get("checkpoint") or {}
    cfg_name = safe_file_name(cfg_req.get("file") or "")
    cfg_src = incoming / cfg_name
    if not cfg_src.is_file():
        raise ValueError("The config (.yaml) is missing: add it again.")
    ckpt_url = normalise_url(ckpt_req["url"]) if ckpt_req.get("url") else ""
    ckpt_name = safe_file_name(ckpt_req.get("file") or (file_name_from_url(ckpt_url) if ckpt_url else ""))
    if kind_of(ckpt_name) != "checkpoint":
        raise ValueError(f"{ckpt_name} doesn't look like model weights (.ckpt, .pth, .th...).")

    model_id = new_id(name, reg)
    entry = ModelEntry(
        id=model_id, name=name, architecture=arch,
        checkpoint=ModelFile(file=ckpt_name, urls=[ckpt_url] if ckpt_url else []),
        config=ModelFile(file=cfg_name, urls=[cfg_req["url"]] if cfg_req.get("url") else []),
        stems=inspect_config(cfg_src)["stems"], license=(req.get("license") or "").strip(),
        notes=(req.get("notes") or "").strip(), trusted_pickle=bool(req.get("trusted_pickle")), source="local",
    )
    folder = entry.folder()
    folder.mkdir(parents=True, exist_ok=True)
    try:
        shutil.move(str(cfg_src), entry.config_path())
        if ckpt_url:
            log("Downloading the model file")

            def shown(done: int, total: int | None, _name: str) -> None:
                if total:
                    progress(done / total)
                    log(f"Downloading {done / 1e6:.0f} / {total / 1e6:.0f} MB")

            downloads.download_url(ckpt_url, entry.checkpoint_path(), shown, should_cancel)
        else:
            src = incoming / ckpt_name
            if not src.is_file():
                raise ValueError("The model file is missing: add it again.")
            shutil.move(str(src), entry.checkpoint_path())
        if should_cancel():
            raise downloads.Cancelled()

        log("Test-loading the model")
        _model, config = msst_bridge.build_model(arch, entry.config_path(), entry.checkpoint_path(),
                                                 trusted_pickle=entry.trusted_pickle)
        stems = list(config.training.instruments)
        if getattr(config.training, "target_instrument", None):
            stems = [str(config.training.target_instrument)]
        entry.stems = [str(s) for s in stems]
        del _model

        log("Recording checksums")
        for mf, path in entry.files():
            mf.sha256 = downloads.verify(entry, mf, path, should_cancel)
        entry.size_mb = round(_mb(entry.checkpoint_path()))
        registry.add_local(entry)
        log(f"Added: {entry.name} ({', '.join(entry.stems)})")
        return entry.id
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        registry.forget_checksums(model_id)
        raise
    finally:
        shutil.rmtree(incoming, ignore_errors=True)


def discard_upload(token: str) -> None:
    shutil.rmtree(_incoming(token), ignore_errors=True)
