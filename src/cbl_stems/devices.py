"""Pick the compute device: NVIDIA GPU (CUDA) -> Apple GPU (MPS) -> CPU."""

import os

import torch

CHOICES = ("auto", "cuda", "mps", "cpu")


def available() -> list[str]:
    found = []
    if torch.cuda.is_available():
        found.append("cuda")
    if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
        found.append("mps")
    found.append("cpu")
    return found


def pick(preference: str = "auto") -> torch.device:
    preference = preference.lower()
    if preference not in CHOICES:
        raise ValueError(f"Unknown device '{preference}'. Use one of: {', '.join(CHOICES)}")
    have = available()
    if preference == "auto":
        return torch.device(have[0])
    if preference not in have:
        raise RuntimeError(
            f"Device '{preference}' isn't available on this computer. Available: {', '.join(have)}"
        )
    return torch.device(preference)


def describe(device: torch.device) -> str:
    if device.type == "cuda":
        props = torch.cuda.get_device_properties(device)
        return f"NVIDIA GPU: {props.name} ({props.total_memory / 1024**3:.1f} GB, CUDA)"
    if device.type == "mps":
        return "Apple GPU (MPS)"
    return f"CPU ({torch.get_num_threads()} threads, {os.cpu_count()} cores)"
