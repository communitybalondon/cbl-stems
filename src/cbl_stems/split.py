"""Split further (M9): the guitar into electric + acoustic, the keys into piano, organ...

Works on a song that's already separated, one group at a time:

- "guitar": the guitar stem -> electric guitar + acoustic guitar. The models listen to the
  guitar stem itself.
- "keys":   the piano and other stems together -> piano, electric piano, organ, synth, rest.
  The models listen to the whole song: on the stems alone they gave half of an organ to the
  synth (the owner's trial, 25 Dec 2026, "From the Inside Out"; see NOTES.md).

How the parts still add up to the stem: each model gives a rough estimate of its instrument;
every moment and frequency of the stem is then shared out between the instruments in
proportion to those estimates (a ratio mask). "Rest" is what no model claimed. A part that is
nearly empty is added to the rest instead of getting a track of its own.

The models are the MVSep "Mega 53 stems" BS-RoFormer (ZFTurbo, MSST release v1.0.21), repacked
as one small model per instrument by noblebarkrr on Hugging Face. No licence is stated, so this
is for our own private use: link to them, don't pass the files on.

On disk, next to the stems they came from:

    stems/<run>/parts/<group>/<part>.flac, split.json    the parts and how they were made
    stems/<run>/parts/heard/<group>-<model>.flac         each model's estimate (16-bit), so that
                                                         ticking other instruments doesn't run
                                                         the slow models again
"""

from __future__ import annotations

import json
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import numpy as np

from . import library, paths

SR = 44100
REPO = "https://huggingface.co/noblebarkrr/BS-Roformer-MVSep-Mega-53-stems/resolve/main/v1"

# model name -> the part it finds, and the exact files (from the owner's downloads, 25 Dec 2026)
MODELS: dict[str, dict] = {
    "electric-guitar": {"part": "electric-guitar", "label": "electric guitar",
                        "ckpt": "cd506bfce9474f91a31001967f2c4935ce4e67f643da3df20d04058da927c553",
                        "config": "e89d0646a99f08e99e56d71de22b5accee2628fd11a91928ad556fc7b8617ecb"},
    "acoustic-guitar": {"part": "acoustic-guitar", "label": "acoustic guitar",
                        "ckpt": "fa386b2e7b1ea4f12b9b5c557444c0dc78648ef4ee299de2759d86457e182b3e",
                        "config": "040148363929b68fd4a4e323358a245938568692ca201fc2f703b6449dc8b569"},
    "piano": {"part": "keys-piano", "label": "piano",
              "ckpt": "8e58ad544386136028ec1f5764bb95a235235492144112d94782ff1333905fe9",
              "config": "c204096de0d784f08202d940b6615c6d2868c640e08adae6b31aace43dd0420f"},
    "organ": {"part": "keys-organ", "label": "organ",
              "ckpt": "14c1c2a26fbd5061be85a31a170b6989ba296871895905ea6a1a048d200895ba",
              "config": "acb480e37c4590eb47126d79a187aa4e10ab2035ff9840f4d783b118e552090b"},
    "synth": {"part": "keys-synth", "label": "synth",
              "ckpt": "04749df7e2fab770a0d26bf9aa4850c1a6cd89547fc8bfe9c9d223602c0afb82",
              "config": "3a0489996305cedf1e44f086f9b0fe9c387c86104f972092b4c9ba5ac8e15b42"},
    "digital-piano": {"part": "keys-electric-piano", "label": "electric piano",
                      "ckpt": "481c741ff36208c9b11860297ff5c9a502873662724d35a437bf64aaade890bd",
                      "config": "84cce33eda082320c57be9ee5f8b14808a5b381f00d28b00a174dcea421ed9b4"},
}
MODEL_MB = 78

# "of": the stems that are split (all needed). "listen": what the models hear.
# "rest": the part for what no model claimed (None: everything goes to one of the parts).
GROUPS: dict[str, dict] = {
    "guitar": {"of": ["guitar"], "listen": "stem", "rest": None, "models": ["electric-guitar", "acoustic-guitar"]},
    "keys": {"of": ["piano", "other"], "listen": "song", "rest": "keys-rest",
             "models": ["piano", "organ", "synth", "digital-piano"]},
}

# A part gets its own track if it's heard (within 15 dB of the group) in at least a tenth of the
# group's playing time, or if it's the loudest part for 8 seconds (a short intro, say).
HEARD_DB, HEARD_SHARE, LEAD_SECONDS = -15.0, 0.10, 8.0
N_FFT, HOP = 4096, 1024
BLOCK_FRAMES = 1024          # the sharing out is done in pieces of about 24 s, to keep memory low

Log = Callable[[str], None]


def models_for(group: str, look_for: list[str] | None = None) -> list[str]:
    """The models to run, in order. look_for: which instruments (keys only; default all)."""
    if group not in GROUPS:
        raise ValueError(f"Can't split '{group}'.")
    every = GROUPS[group]["models"]
    if GROUPS[group]["rest"] is None or look_for is None:
        return list(every)
    unknown = [m for m in look_for if m not in every]
    if unknown:
        raise ValueError(f"Can't look for: {', '.join(unknown)}.")
    chosen = [m for m in every if m in look_for]
    if not chosen:
        raise ValueError("Tick at least one instrument to look for.")
    return chosen


# --- the models ---------------------------------------------------------------------------------
def model_files(name: str) -> tuple[Path, Path]:
    d = paths.models_dir() / "split" / name
    base = f"bs_mega_53stem_{name}_mvsep"
    return d / f"{base}_config.yaml", d / f"{base}.ckpt"


def is_installed(name: str) -> bool:
    return all(f.is_file() for f in model_files(name))


def fetch_model(name: str, log: Log = print, should_cancel=None) -> tuple[Path, Path]:
    """The model's two files, downloaded once and checked against their known checksums."""
    from . import downloads

    config, ckpt = model_files(name)
    for file, sha in ((config, MODELS[name]["config"]), (ckpt, MODELS[name]["ckpt"])):
        if file.is_file() and downloads.sha256_of(file) == sha:
            continue
        file.unlink(missing_ok=True)
        file.parent.mkdir(parents=True, exist_ok=True)
        log(f"Downloading the {MODELS[name]['label']} model ({MODEL_MB} MB, only once)")
        try:
            downloads.download_url(f"{REPO}/{file.name}", file, lambda *a: None, should_cancel)
        except OSError as e:     # (includes urllib's errors)
            raise RuntimeError(f"Couldn't download the {MODELS[name]['label']} model: {e}") from e
        if downloads.sha256_of(file) != sha:
            file.unlink(missing_ok=True)
            raise RuntimeError(f"The {MODELS[name]['label']} model didn't download correctly, or it was changed "
                               "on Hugging Face. Try again.")
    return config, ckpt


def estimate(name: str, audio: np.ndarray, device, *, progress=None, should_cancel=None, log: Log = print) -> np.ndarray:
    """One instrument's rough estimate from `audio` (channels, samples). Tests swap this out."""
    from . import msst_bridge, separate

    config_file, ckpt = fetch_model(name, log, should_cancel)
    model, config = msst_bridge.build_model("bs_roformer", config_file, ckpt)
    model.to(device)
    inf = config.inference
    try:
        out = separate.demix_with_retry(
            model, audio, num_stems=1, chunk_size=int(getattr(inf, "chunk_size", None) or config.audio.chunk_size),
            num_overlap=int(getattr(inf, "num_overlap", 2) or 2), batch_size=1, sample_rate=SR, device=device,
            amp_dtype=separate.amp_dtype_for(device, config), progress=progress, should_cancel=should_cancel,
            log=lambda text: log(text) if text.startswith("Out of memory") else None)[0]
    finally:
        del model
        separate._free_memory(device)
    return out[0]


# --- sharing out ----------------------------------------------------------------------------------
def share_out(stem: np.ndarray, estimates: dict[str, np.ndarray], rest: str | None) -> dict[str, np.ndarray]:
    """Split `stem` (channels, samples) between the parts in proportion to their estimates.

    The parts add up to the stem. Done in blocks lined up with the STFT frames, each with a
    margin on both sides that is thrown away, so the result is the same as in one go.
    """
    import torch
    import torch.nn.functional as F

    win = torch.hann_window(N_FFT)
    names = [*estimates, *([rest] if rest else [])]
    length = stem.shape[-1]
    margin = N_FFT + HOP          # samples; more than a window's reach
    margin -= margin % HOP
    step = BLOCK_FRAMES * HOP
    out = {n: np.zeros_like(stem, dtype=np.float32) for n in names}

    def spec(x: np.ndarray, a: int, b: int) -> torch.Tensor:
        t = torch.from_numpy(np.ascontiguousarray(x[:, max(a, 0):min(b, length)])).float()
        t = F.pad(t, (max(0, -a), max(0, b - length)))     # silence before the start / after the end
        return torch.stft(t, N_FFT, HOP, window=win, return_complex=True)

    for start in range(0, length, step):
        a, b = start - margin, min(start + step, length) + margin
        s = spec(stem, a, b)
        ests = [spec(e, a, b) for e in estimates.values()]
        mags = [e.abs() ** 2 for e in ests]
        if rest:
            mags.append((s - sum(ests)).abs() ** 2)
        total = sum(mags)
        even = 1.0 / len(names)
        n = min(step, length - start)
        for name, m in zip(names, mags):
            mask = torch.where(total > 1e-8, m / (total + 1e-10), torch.full_like(m, even))
            y = torch.istft(s * mask, N_FFT, HOP, window=win, length=b - a)
            out[name][:, start:start + n] = y[:, margin:margin + n].numpy()
    return out


def nearly_empty(parts: dict[str, np.ndarray], sr: int = SR) -> list[str]:
    """The parts with too little in them for a track of their own (see HEARD_DB above)."""
    size = 2 * sr
    n = min(p.shape[-1] for p in parts.values()) // size
    if n < 2:
        return []

    def power(x: np.ndarray) -> np.ndarray:
        return (x[:, : n * size].reshape(x.shape[0], n, size) ** 2).mean((0, 2))

    p = {k: power(x) for k, x in parts.items()}
    whole = power(sum(parts.values()))
    playing = whole > max(whole.max() * 1e-4, 1e-12)
    if not playing.any():
        return []
    playing &= whole > np.median(whole[playing]) * 1e-2
    loudest = np.max(list(p.values()), axis=0)
    out = []
    for k, x in p.items():
        heard = ((x > whole * 10 ** (HEARD_DB / 10)) & playing).sum() / max(1, playing.sum())
        leads = 2.0 * ((x >= loudest) & playing).sum()
        if heard < HEARD_SHARE and leads < LEAD_SECONDS:
            out.append(k)
    return out


# --- the estimates kept on disk --------------------------------------------------------------------
def _heard_file(run_dir: Path, group: str, model: str) -> Path:
    return run_dir / "parts" / "heard" / f"{group}-{model}.flac"


def heard(run_dir: Path, group: str) -> list[str]:
    """The models already run for this group."""
    return [m for m in GROUPS[group]["models"] if _heard_file(run_dir, group, m).is_file()]


def _write_heard(path: Path, audio: np.ndarray) -> None:
    import soundfile as sf

    path.parent.mkdir(parents=True, exist_ok=True)
    peak = float(np.abs(audio).max(initial=0))
    gain = min(1.0, 0.999 / peak) if peak else 1.0
    path.with_suffix(".json").write_text(json.dumps({"gain": gain}), encoding="utf-8")
    tmp = path.with_suffix(".part")
    sf.write(str(tmp), (audio * gain).T, SR, format="FLAC", subtype="PCM_16")
    tmp.replace(path)


def _read_heard(path: Path) -> np.ndarray:
    from . import audio_io

    gain = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))["gain"]
    return audio_io.load(path, SR, 2) / gain


# --- the whole job ----------------------------------------------------------------------------------
def split(slug: str, run: str, group: str, look_for: list[str] | None = None, *, device: str = "auto",
          progress: Callable[[float], None] | None = None, should_cancel: Callable[[], bool] | None = None,
          log: Log = print) -> dict:
    """Split one group of a run and write its parts. Returns split.json's contents."""
    from . import audio_io, devices
    from .separate import Cancelled

    names = models_for(group, look_for)
    g = GROUPS[group]
    info = library.run_info(slug, run)
    missing = [s for s in g["of"] if s not in info["stems"]]
    if missing:
        raise RuntimeError(f"This separation has no {' or '.join(missing)} stem to split.")
    folder = library.song_dir(slug)
    run_dir = folder / "stems" / library._check_name(run)
    report = progress or (lambda f: None)
    began = time.perf_counter()

    log(f"Loading the {' and '.join(g['of'])} stem{'s' if len(g['of']) > 1 else ''}")
    # At full level, as in the song (the stems may have been turned down together when written).
    down = 10 ** (float(info.get("gain_db") or 0.0) / 20)
    stem = sum(audio_io.load(run_dir / f"{s}.flac", SR, 2) for s in g["of"]) / down
    length = stem.shape[-1]
    song = None
    todo = [m for m in names if m not in heard(run_dir, group)]
    dev = devices.pick(device)
    log(f"Device: {devices.describe(dev)}")
    estimates: dict[str, np.ndarray] = {}
    for m in names:
        if should_cancel and should_cancel():
            raise Cancelled()
        if m not in todo:
            est = _read_heard(_heard_file(run_dir, group, m))
        else:
            k = todo.index(m)
            log(f"Finding the {MODELS[m]['label']} ({k + 1} of {len(todo)})")
            if g["listen"] == "stem":
                hears = stem
            else:
                if song is None:
                    song = _whole_song(folder, info, length)
                hears = song
            est = estimate(m, hears, dev, progress=lambda f, k=k: report((k + f) / len(todo) * 0.96),
                           should_cancel=should_cancel, log=log)
            _write_heard(_heard_file(run_dir, group, m), est)
        estimates[MODELS[m]["part"]] = _fit(est, length)
    song = None

    log("Finding what belongs to each part")
    parts = share_out(stem, estimates, g["rest"])
    del estimates
    report(0.98)
    folded = [p for p in nearly_empty(parts) if p != g["rest"]] if g["rest"] else []
    for p in folded:
        parts[g["rest"]] += parts.pop(p)

    left = stem - sum(parts.values())
    adds_up = 10 * np.log10(float((left ** 2).mean()) / max(float((stem ** 2).mean()), 1e-12) + 1e-12)
    peak = max(float(np.abs(p).max()) for p in parts.values()) * down
    gain = 1.0 if peak <= 0.999 else 0.999 / peak
    data = {
        "group": group, "of": g["of"], "parts": list(parts), "folded": folded, "looked_for": names,
        "listened_to": g["listen"], "gain_db": round(float(20 * np.log10(gain)), 3),
        "adds_up_db": round(float(adds_up), 1), "device": dev.type,
        "seconds": round(time.perf_counter() - began, 1),
        "models": {m: MODELS[m]["ckpt"] for m in names},
        "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    # Written next to the old parts first, then swapped, so a crash can't leave half a split.
    new, final = run_dir / "parts" / f"{group}.new", run_dir / "parts" / group
    shutil.rmtree(new, ignore_errors=True)
    gain = down * 10 ** (data["gain_db"] / 20)
    for name, audio in parts.items():
        audio_io.write_flac(new / f"{name}.flac", audio * gain, SR)
    (new / "split.json").write_text(json.dumps(data, indent=1), encoding="utf-8")
    shutil.rmtree(final, ignore_errors=True)
    new.replace(final)
    forget_notes_and_renders(slug, run, group)
    report(1.0)
    return data


def _whole_song(folder: Path, info: dict, length: int) -> np.ndarray:
    from . import audio_io

    src = library.source_file(folder)
    if not src:
        raise RuntimeError("This song has no source file, and the keys are found by listening to the whole song.")
    x = audio_io.load(src, SR, 2)
    a = int(round((info.get("start") or 0.0) * SR))     # a test excerpt starts later in the song
    return _fit(x[:, a:], length)


def _fit(x: np.ndarray, length: int) -> np.ndarray:
    if x.shape[-1] >= length:
        return x[:, :length]
    return np.pad(x, ((0, 0), (0, length - x.shape[-1])))


def forget_notes_and_renders(slug: str, run: str, group: str) -> None:
    """Notes and high-quality key renders made from this group's parts before are out of date."""
    folder = library.song_dir(slug)
    names = [p for p, g in library.PART_GROUP.items() if g == group]
    for p in names:
        for old in [*folder.glob(f"notes/{p}.json"), *folder.glob(f"notes/*/{p}.json"),
                    *folder.glob(f"pitched/{run}/*/{p}.flac")]:
            old.unlink(missing_ok=True)


def forget(run_dir: Path) -> None:
    """The stems were made again: parts split from the old ones no longer fit them."""
    shutil.rmtree(run_dir / "parts", ignore_errors=True)
