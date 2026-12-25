"""Trial: can the guitar, piano and "other" stems be split further? (M9)

    uv run python tools/split_trial.py "From the Inside Out"

Give it part of a song's file name (searched in the library, ~/Music and ~/Downloads) or a full
path. It separates the song into six stems if needed (nothing is added to the app's library),
downloads the per-instrument models (about 80 MB each, once), runs each of them, and writes
the parts to data/split-trial/<song>/ to listen to, with a report.json.

The models are the MVSep "Mega 53 stems" BS-RoFormer (ZFTurbo, MSST release v1.0.21), repacked
as one small model per instrument by noblebarkrr on Hugging Face. No licence is stated, so this
is for our own private use: link to them, don't pass the files on.

How a stem is split so its parts still add up to it: each model gives a rough estimate of its
instrument; every moment and frequency of the stem is then shared out between the instruments
in proportion to those estimates (a ratio mask). "Rest" is what no model claimed.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
from pathlib import Path

import numpy as np
import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cbl_stems import audio_io, devices, downloads, library, msst_bridge, paths, registry, separate  # noqa: E402

SR = 44100
REPO = "https://huggingface.co/noblebarkrr/BS-Roformer-MVSep-Mega-53-stems/resolve/main/v1"
AUDIO = {".mp3", ".wav", ".flac", ".m4a", ".aiff", ".aif", ".ogg"}
GUITARS = ["electric-guitar", "acoustic-guitar"]
KEYS = ["piano", "digital-piano", "organ", "synth"]


def find_song(text: str) -> Path:
    p = Path(text).expanduser()
    if p.is_file():
        return p
    words = text.lower().split()
    places = [library.library_dir(), Path.home() / "Documents" / "CBL Stems" / "library",
              Path.home() / "Music", Path.home() / "Downloads"]
    found = []
    for place in places:
        if place.is_dir():
            for f in place.rglob("*"):
                if f.suffix.lower() in AUDIO and all(w in f.stem.lower() for w in words) and "stems" not in f.parts:
                    found.append(f)
    if not found:
        raise SystemExit(f'No song found for "{text}". Give the full path instead (drag the file into this window).')
    if len(found) > 1:
        print("More than one match, using the first:")
        for f in found[:5]:
            print("  ", f)
    return found[0]


def get_model(name: str) -> tuple[Path, Path] | None:
    folder = paths.models_dir() / "split" / name
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    for suffix in ("_config.yaml", ".ckpt"):
        file = folder / f"bs_mega_53stem_{name}_mvsep{suffix}"
        if not file.is_file():
            try:
                downloads.download_url(f"{REPO}/{file.name}", file)
            except urllib.error.HTTPError as e:
                print(f"  {name}: not available ({e.code}), skipped")
                return None
        out.append(file)
    return out[0], out[1]


def run_model(name: str, mix: np.ndarray, device: torch.device) -> tuple[np.ndarray | None, dict]:
    """One instrument's estimate from `mix` (channels, samples)."""
    files = get_model(name)
    if files is None:
        return None, {"skipped": True}
    config_file, ckpt = files
    plain = msst_bridge.read_config_yaml(config_file)
    arch = msst_bridge.guess_architecture(plain, config_file.name) or "bs_roformer"
    model, config = msst_bridge.build_model(arch, config_file, ckpt)
    model.to(device)
    stems = msst_bridge.stems_in_config(plain) or [name]
    inf = config.inference
    chunk = int(getattr(inf, "chunk_size", None) or config.audio.chunk_size)
    t = time.perf_counter()
    tty = sys.stdout.isatty()

    def show(f: float) -> None:
        if tty:
            print(f"\r  {name}: {f * 100:3.0f}%", end="", flush=True)

    out = separate.demix(model, mix, num_stems=len(stems), chunk_size=chunk,
                         num_overlap=int(getattr(inf, "num_overlap", 2) or 2), batch_size=1, device=device,
                         amp_dtype=separate.amp_dtype_for(device, config), progress=show)
    secs = time.perf_counter() - t
    k = next((i for i, s in enumerate(stems) if s.lower().replace("_", "-") == name), 0)
    params = sum(p.numel() for p in model.parameters())
    del model
    separate._free_memory(device)
    print(f"{chr(13) if tty else ''}  {name}: {secs:.0f} s" + " " * 10)
    return out[k], {"seconds": round(secs, 1), "architecture": arch, "stems_in_model": stems,
                    "million_params": round(params / 1e6, 1), "chunk_seconds": round(chunk / SR, 1),
                    "sha256": downloads.sha256_of(ckpt)}


def share_out(stem: np.ndarray, estimates: dict[str, np.ndarray], rest: bool) -> dict[str, np.ndarray]:
    """Split `stem` between the instruments in proportion to their estimates; the parts add up to it."""
    n_fft, hop = 4096, 1024
    win = torch.hann_window(n_fft)

    def spec(x: np.ndarray) -> torch.Tensor:
        return torch.stft(torch.from_numpy(x).float(), n_fft, hop, window=win, return_complex=True)

    names = list(estimates)
    mags = [spec(estimates[n]).abs() ** 2 for n in names]
    if rest:
        names.append("rest")
        mags.append(spec(stem - sum(estimates.values())).abs() ** 2)
    total = sum(mags) + 1e-10
    s = spec(stem)
    even = 1.0 / len(names)
    out = {}
    for n, m in zip(names, mags):
        mask = torch.where(total > 1e-8, m / total, torch.full_like(m, even))
        out[n] = torch.istft(s * mask, n_fft, hop, window=win, length=stem.shape[-1]).numpy()
    return out


def db(x: np.ndarray, ref: np.ndarray | None = None) -> float:
    e = float((x ** 2).mean()) + 1e-12
    r = float((ref ** 2).mean()) + 1e-12 if ref is not None else 1.0
    return round(float(10 * np.log10(e / r)), 1)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("song", help="part of the song's file name, or its full path")
    ap.add_argument("--device", default="auto", choices=["auto", "cuda", "mps", "cpu"])
    ap.add_argument("--start", type=float, default=0.0, help="start at this many seconds")
    ap.add_argument("--duration", type=float, help="only this many seconds (default: the whole song)")
    args = ap.parse_args()

    song = find_song(args.song)
    device = devices.pick(args.device)
    out = paths.app_home() / "split-trial" / library.slugify(song.stem)
    out.mkdir(parents=True, exist_ok=True)
    print(f"Song:   {song}\nDevice: {devices.describe(device)}\nOutput: {out}\n")
    began = time.perf_counter()

    entry = registry.load().get("bs-roformer-sw")
    base = out / "base"
    suffix = f"__excerpt-{args.start:g}s" if args.start or args.duration else ""
    folder = next((p for p in (base / "stems").glob("bs-roformer-sw*")
                   if (suffix in p.name if suffix else p.name == "bs-roformer-sw") and (p / "run.json").is_file()), None)
    if folder is None:
        if not entry.is_installed():
            downloads.fetch_model(entry)
        print("1. Separating the song into six stems")
        separate.separate_file(song, entry, device_pref=args.device, song_folder=base, start=args.start,
                               duration=args.duration)
        folder = next(p for p in (base / "stems").glob("bs-roformer-sw*") if suffix in p.name)
    else:
        print("1. Six stems: already done")
    undo = 10 ** (-json.loads((folder / "run.json").read_text()).get("gain_db", 0.0) / 20)
    stem = {n: audio_io.load(folder / f"{n}.flac", SR) * undo for n in ("guitar", "piano", "other")}
    mix = audio_io.load(song, SR, start=args.start, duration=args.duration)
    n = min(mix.shape[-1], *(s.shape[-1] for s in stem.values()))
    mix, stem = mix[:, :n], {k: v[:, :n] for k, v in stem.items()}
    keys = stem["piano"] + stem["other"]

    report: dict = {"song": song.name, "seconds": round(n / SR, 1), "device": devices.describe(device),
                    "models": {}, "levels_db": {k: db(v, mix) for k, v in stem.items()}, "parts_db": {}, "files": []}

    def estimates(names: list[str], source: np.ndarray, label: str) -> dict[str, np.ndarray]:
        got = {}
        for name in names:
            est, info = run_model(name, source, device)
            report["models"][f"{name} (from {label})"] = info
            if est is not None:
                got[name] = est
        return got

    def write(folder_name: str, parts: dict[str, np.ndarray], whole: np.ndarray) -> None:
        peak = max(max(float(np.abs(p).max()) for p in parts.values()), 1e-9)
        gain = min(1.0, 0.98 / peak)
        for name, audio in parts.items():
            f = out / folder_name / f"{name}.flac"
            audio_io.write_flac(f, audio * gain, SR)
            report["files"].append(str(f.relative_to(out)))
            report["parts_db"][f"{folder_name}/{name}"] = db(audio, whole)
        left = whole - sum(parts.values())
        report["parts_db"][f"{folder_name} adds up within"] = db(left, whole)

    print("\n2. Guitars, from the guitar stem")
    est = estimates(GUITARS, stem["guitar"], "guitar stem")
    if len(est) == 2:
        write("guitar A (split from the guitar stem)", share_out(stem["guitar"], est, rest=False), stem["guitar"])
    print("\n3. Guitars, listening to the whole song")
    est = estimates(GUITARS, mix, "whole song")
    if len(est) == 2:
        write("guitar B (guided by the whole song)", share_out(stem["guitar"], est, rest=False), stem["guitar"])
    print("\n4. Keys, from the piano and other stems together")
    est = estimates(KEYS, keys, "piano + other")
    if est:
        write("keys A (split from piano + other)", share_out(keys, est, rest=True), keys)
    print("\n5. Keys, listening to the whole song")
    est = estimates(KEYS, mix, "whole song")
    if est:
        write("keys B (guided by the whole song)", share_out(keys, est, rest=True), keys)

    report["minutes"] = round((time.perf_counter() - began) / 60, 1)
    (out / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\nDone in {report['minutes']} minutes. Listen to the folders in:\n  {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
