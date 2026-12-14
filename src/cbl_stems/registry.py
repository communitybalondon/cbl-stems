"""The model registry: which models exist, where to get them, whether they're installed.

Two files are merged:
  - models/registry.yaml            (ships with the app)
  - <models dir>/registry.local.yaml (models you added yourself)
A local entry with the same id overrides the built-in one.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from . import paths

LOCAL_REGISTRY_NAME = "registry.local.yaml"
CHECKSUMS_NAME = "checksums.json"


@dataclass
class ModelFile:
    file: str
    urls: list[str] = field(default_factory=list)
    sha256: str = ""
    # Some publishers only give the start of the hash (Meta's Demucs files have
    # its first 8 characters in their names); checked when the full one isn't known.
    sha256_prefix: str = ""

    @classmethod
    def from_dict(cls, d: dict) -> "ModelFile":
        return cls(file=d["file"], urls=list(d.get("urls") or []), sha256=d.get("sha256") or "",
                   sha256_prefix=d.get("sha256_prefix") or "")

    def to_dict(self) -> dict:
        d: dict = {"file": self.file, "urls": self.urls, "sha256": self.sha256}
        if self.sha256_prefix:
            d["sha256_prefix"] = self.sha256_prefix
        return d


@dataclass
class ModelEntry:
    id: str
    name: str
    architecture: str
    checkpoint: ModelFile
    config: ModelFile
    stems: list[str] = field(default_factory=list)
    size_mb: int | None = None
    license: str = ""
    notes: str = ""
    trusted_pickle: bool = False
    source: str = "builtin"  # "builtin" or "local"

    @classmethod
    def from_dict(cls, d: dict, source: str) -> "ModelEntry":
        return cls(
            id=d["id"],
            name=d.get("name", d["id"]),
            architecture=d["architecture"],
            checkpoint=ModelFile.from_dict(d["checkpoint"]),
            config=ModelFile.from_dict(d["config"]),
            stems=list(d.get("stems") or []),
            size_mb=d.get("size_mb"),
            license=d.get("license", ""),
            notes=d.get("notes", ""),
            trusted_pickle=bool(d.get("trusted_pickle", False)),
            source=source,
        )

    def to_dict(self) -> dict:
        d = {
            "id": self.id,
            "name": self.name,
            "architecture": self.architecture,
            "stems": self.stems,
            "checkpoint": self.checkpoint.to_dict(),
            "config": self.config.to_dict(),
            "license": self.license,
            "notes": self.notes,
        }
        if self.size_mb:
            d["size_mb"] = self.size_mb
        if self.trusted_pickle:
            d["trusted_pickle"] = True
        return d

    # --- local files ---------------------------------------------------------
    def folder(self) -> Path:
        return paths.models_dir() / self.id

    def checkpoint_path(self) -> Path:
        return self.folder() / self.checkpoint.file

    def config_path(self) -> Path:
        return self.folder() / self.config.file

    def is_installed(self) -> bool:
        return self.checkpoint_path().is_file() and self.config_path().is_file()

    def files(self) -> list[tuple[ModelFile, Path]]:
        return [(self.config, self.config_path()), (self.checkpoint, self.checkpoint_path())]


@dataclass
class Registry:
    models: dict[str, ModelEntry]
    default_id: str | None
    builtin_ids: set[str] = field(default_factory=set)  # ids in models/registry.yaml

    def get(self, model_id: str | None) -> ModelEntry:
        model_id = model_id or self.default_id
        if not model_id:
            raise KeyError("No model given and no default set in the registry.")
        if model_id not in self.models:
            known = ", ".join(self.models) or "(none)"
            raise KeyError(f"Unknown model '{model_id}'. Known models: {known}")
        return self.models[model_id]


def _read_yaml(path: Path) -> dict:
    if not path.is_file():
        return {}
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def local_registry_path() -> Path:
    return paths.models_dir() / LOCAL_REGISTRY_NAME


def load() -> Registry:
    builtin = _read_yaml(paths.BUILTIN_REGISTRY)
    local = _read_yaml(local_registry_path())
    models: dict[str, ModelEntry] = {}
    for d in builtin.get("models") or []:
        models[d["id"]] = ModelEntry.from_dict(d, "builtin")
    builtin_ids = set(models)
    for d in local.get("models") or []:
        models[d["id"]] = ModelEntry.from_dict(d, "local")
    default_id = local.get("default") or builtin.get("default")
    if default_id not in models:
        default_id = builtin.get("default")
    return Registry(models=models, default_id=default_id, builtin_ids=builtin_ids)


def add_local(entry: ModelEntry) -> None:
    data = _read_yaml(local_registry_path())
    items = [m for m in (data.get("models") or []) if m.get("id") != entry.id]
    items.append(entry.to_dict())
    data["models"] = items
    _write_local(data)


def remove_local(model_id: str) -> bool:
    """Take one of your own models out of registry.local.yaml. True if it was there."""
    data = _read_yaml(local_registry_path())
    items = data.get("models") or []
    kept = [m for m in items if m.get("id") != model_id]
    if len(kept) == len(items):
        return False
    data["models"] = kept
    if data.get("default") == model_id:
        data.pop("default")
    _write_local(data)
    return True


def set_default(model_id: str) -> None:
    data = _read_yaml(local_registry_path())
    data["default"] = model_id
    _write_local(data)


def _write_local(data: dict) -> None:
    with open(local_registry_path(), "w", encoding="utf-8") as f:
        yaml.safe_dump(data, f, sort_keys=False, allow_unicode=True)


# --- recorded checksums (trust on first download) ---------------------------
def _checksums_path() -> Path:
    return paths.models_dir() / CHECKSUMS_NAME


def recorded_checksums() -> dict[str, str]:
    p = _checksums_path()
    if not p.is_file():
        return {}
    return json.loads(p.read_text(encoding="utf-8"))


def record_checksum(key: str, sha256: str) -> None:
    data = recorded_checksums()
    data[key] = sha256
    _checksums_path().write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")


def forget_checksums(model_id: str) -> None:
    """After deleting a model's files: a new download may be a newer file."""
    data = recorded_checksums()
    kept = {k: v for k, v in data.items() if not k.startswith(model_id + "/")}
    if kept != data:
        _checksums_path().write_text(json.dumps(kept, indent=2, sort_keys=True), encoding="utf-8")
