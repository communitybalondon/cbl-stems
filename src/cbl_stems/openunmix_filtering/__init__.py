"""Open-Unmix's `filtering.py` (Wiener filter), copied from openunmix 1.3.0 (MIT, see LICENSE).

HTDemucs (via vendor/msst) imports `openunmix.filtering.wiener`. The openunmix
package itself needs torchaudio, which this app avoids (its builds must match
PyTorch's exactly). This one file only needs PyTorch, so it's copied here and
registered as `openunmix.filtering` when the real package isn't installed.
"""

import importlib.util
import sys
import types


def install() -> None:
    if "openunmix.filtering" in sys.modules or importlib.util.find_spec("openunmix") is not None:
        return
    from . import filtering

    pkg = types.ModuleType("openunmix")
    pkg.__path__ = []  # a package with no files of its own
    pkg.filtering = filtering
    sys.modules["openunmix"] = pkg
    sys.modules["openunmix.filtering"] = filtering
