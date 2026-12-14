"""Build a separation model using ZFTurbo's Music-Source-Separation-Training code.

That project (vendor/msst, MIT licence) is the reference code most new community
checkpoints are released for. We use it only to *construct* the model from its
.yaml config; loading weights and running inference are done in our own code
(separate.py), so we get progress reporting, cancelling and memory handling.

Updating the vendored code (to pick up new architectures):
    git -C vendor/msst pull origin main   (then commit the new submodule pointer)
"""

from __future__ import annotations

import subprocess
import sys
import warnings
from pathlib import Path

import torch

from . import paths

# Architectures tested with this app. Others that vendor/msst supports may also
# work; they're allowed, with a warning.
TESTED_ARCHITECTURES = {"bs_roformer", "mel_band_roformer"}
# Need extra packages we don't install yet (see NOTES.md).
UNSUPPORTED_ARCHITECTURES = {"htdemucs": "needs the 'demucs' package, planned for M4"}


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
    try:
        out = subprocess.run(
            ["git", "-C", str(paths.MSST_DIR), "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=5,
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
    if architecture in UNSUPPORTED_ARCHITECTURES:
        raise RuntimeError(f"Architecture '{architecture}' isn't supported yet: {UNSUPPORTED_ARCHITECTURES[architecture]}")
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
