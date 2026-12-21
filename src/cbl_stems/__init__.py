"""CBL Stems: local stem separation engine."""

import os

# Let PyTorch run any operation the Apple GPU doesn't support on the CPU instead
# of failing. Must be set before torch is imported anywhere.
os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")

__version__ = "0.10.0"
