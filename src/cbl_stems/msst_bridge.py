"""Build a separation model using ZFTurbo's Music-Source-Separation-Training code.

That project (vendor/msst, MIT licence) is the reference code most new community
checkpoints are released for. We use it only to *construct* the model from its
.yaml config; loading weights and running inference are done in our own code
(separate.py), so we get progress reporting, cancelling and memory handling.

Updating the vendored code (to pick up new architectures):
    git -C vendor/msst pull origin main   (then commit the new submodule pointer)
"""

from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
import warnings
from pathlib import Path

import torch

from . import paths

# Architectures tested with this app. Others that vendor/msst supports may also
# work; they're allowed, with a warning.
TESTED_ARCHITECTURES = {"bs_roformer", "mel_band_roformer", "htdemucs"}
# The ones most new models use, listed first when adding a model.
COMMON_ARCHITECTURES = ["bs_roformer", "mel_band_roformer", "htdemucs", "scnet", "mdx23c", "segm_models"]
# Python packages an architecture needs beyond what CBL Stems installs.
NEEDS_PACKAGE = {"htdemucs": "demucs", "segm_models": "segmentation_models_pytorch", "torchseg": "torchseg",
                 "bs_mamba2": "mamba_ssm", "bandit": "asteroid"}


def architectures() -> list[dict]:
    """Every model type vendor/msst can build (read from its code, so updating
    vendor/msst brings new ones with no change here)."""
    found: list[str] = []
    try:
        text = (paths.MSST_DIR / "utils" / "settings.py").read_text(encoding="utf-8")
        start = text.index("def get_model_from_config")
        for m in re.finditer(r"model_type\s*(?:==\s*'([a-z0-9_]+)'|in\s*\(([^)]*)\))", text[start:]):
            names = [m.group(1)] if m.group(1) else re.findall(r"'([a-z0-9_]+)'", m.group(2))
            for n in names:
                if n not in found:
                    found.append(n)
    except (OSError, ValueError):
        found = list(COMMON_ARCHITECTURES)
    order = [a for a in COMMON_ARCHITECTURES if a in found] + sorted(a for a in found if a not in COMMON_ARCHITECTURES)
    out = []
    for a in order:
        pkg = NEEDS_PACKAGE.get(a)
        missing = bool(pkg) and importlib.util.find_spec(pkg) is None
        out.append({"id": a, "tested": a in TESTED_ARCHITECTURES, "common": a in COMMON_ARCHITECTURES,
                    "missing_package": pkg if missing else None})
    return out


def read_config_yaml(config_path: Path) -> dict:
    """Read a model .yaml as plain data (its !!python/tuple tags etc. become lists)."""
    import yaml

    class Loader(yaml.SafeLoader):
        pass

    def any_tag(loader, _suffix, node):
        if isinstance(node, yaml.SequenceNode):
            return loader.construct_sequence(node, deep=True)
        if isinstance(node, yaml.MappingNode):
            return loader.construct_mapping(node, deep=True)
        return loader.construct_scalar(node)

    Loader.add_multi_constructor("", any_tag)
    with open(config_path, "r", encoding="utf-8") as f:
        data = yaml.load(f, Loader=Loader)
    if not isinstance(data, dict):
        raise ValueError("This doesn't look like a model config (.yaml).")
    return data


def guess_architecture(config: dict, file_name: str = "") -> str | None:
    """Best guess at the model type: from its file name if that names a type
    (e.g. "config_vocals_mel_band_roformer.yaml"), else from the settings in it.
    None if unsure."""
    name = file_name.lower().replace("-", "_")
    for a in sorted((x["id"] for x in architectures()), key=len, reverse=True):
        if a in name:
            return a
    model = config.get("model") if isinstance(config.get("model"), dict) else {}
    keys = set(model)
    if "htdemucs" in config or "hdemucs" in config:
        return "htdemucs"
    if "freqs_per_bands" in keys:
        return "bs_roformer"
    if "num_bands" in keys and "freq_transformer_depth" in keys:
        return "mel_band_roformer"
    if "band_SR" in keys and "compress" in keys:
        return "scnet"
    if {"num_subbands", "num_scales"} <= keys:
        return "mdx23c"
    if "encoder_name" in keys:
        return "segm_models"
    return None


def stems_in_config(config: dict) -> list[str]:
    training = config.get("training") or {}
    if training.get("target_instrument"):
        return [str(training["target_instrument"])]
    return [str(s) for s in training.get("instruments") or []]


def _ensure_on_path() -> None:
    if not (paths.MSST_DIR / "utils" / "settings.py").is_file():
        raise RuntimeError(
            f"The separation code isn't in {paths.MSST_DIR}.\n"
            "Run this in the cbl-stems folder:  git submodule update --init"
        )
    p = str(paths.MSST_DIR)
    if p not in sys.path:
        sys.path.insert(0, p)
    # The vendored attention code uses an API PyTorch has deprecated; harmless.
    warnings.filterwarnings("ignore", message=r".*sdp_kernel.*", category=FutureWarning)


def msst_version() -> str:
    # The packaged app has no git: its build writes the commit into this file.
    pinned = paths.MSST_DIR / ".cbl-msst-commit"
    if pinned.is_file():
        return pinned.read_text().strip()[:7]
    try:
        out = subprocess.run(
            ["git", "-C", str(paths.MSST_DIR), "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=5, **paths.no_window(),
        )
        return out.stdout.strip() or "unknown"
    except Exception:
        return "unknown"


def _unwrap_state_dict(obj):
    if isinstance(obj, dict):
        for key in ("state", "state_dict", "model_state_dict"):
            if key in obj and isinstance(obj[key], dict):
                obj = obj[key]
    # torch.compile adds this prefix when a model is saved compiled
    return {k.removeprefix("_orig_mod."): v for k, v in obj.items()}


def load_config(architecture: str, config_path: Path):
    _ensure_on_path()
    from utils.settings import load_config as msst_load_config  # type: ignore

    return msst_load_config(architecture, str(config_path))


def build_model(architecture: str, config_path: Path, checkpoint_path: Path, trusted_pickle: bool = False):
    """Return (model, config). The model is on the CPU in eval mode."""
    pkg = NEEDS_PACKAGE.get(architecture)
    if pkg and importlib.util.find_spec(pkg) is None:
        raise RuntimeError(
            f"Model type '{architecture}' needs the Python package '{pkg}', which isn't installed. "
            f"In Terminal, in the cbl-stems folder: uv add {pkg}"
        )
    if architecture == "htdemucs":
        from .openunmix_filtering import install

        install()  # HTDemucs imports openunmix.filtering
    if architecture not in TESTED_ARCHITECTURES:
        print(f"Note: architecture '{architecture}' hasn't been tested with CBL Stems yet.")

    _ensure_on_path()
    from utils.settings import get_model_from_config  # type: ignore

    model, config = get_model_from_config(architecture, str(config_path))

    # Safe mode first: only loads tensors, can't run code hidden in the file.
    try:
        state = torch.load(checkpoint_path, map_location="cpu", weights_only=True)
    except Exception as safe_error:
        if not trusted_pickle:
            raise RuntimeError(
                f"{checkpoint_path.name} can't be loaded in safe mode ({safe_error}).\n"
                "Only if you trust where it came from, mark the model 'trusted_pickle: true' in the registry."
            ) from safe_error
        state = torch.load(checkpoint_path, map_location="cpu", weights_only=False)

    model.load_state_dict(_unwrap_state_dict(state))
    model.eval()
    return model, config
