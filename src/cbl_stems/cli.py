"""Command line.

    cbl-stems app                       start the browser app (library, player, mixer)
    cbl-stems info                      what this computer can use
    cbl-stems models                    list models and whether they're downloaded
    cbl-stems download [MODEL]          download a model (default model if none given)
    cbl-stems separate SONG [options]   split a song into stems
    cbl-stems analyse SONG              beats, BPM, key (SONG = a library song name or folder)
    cbl-stems notes SONG [stems]        notes of the stems, for the piano roll
    cbl-stems add-model ...             add your own checkpoint + config (or use Models > Add a model)
    cbl-stems set-default MODEL
    cbl-stems verify [MODEL]            check downloaded model files against their checksums
    cbl-stems delete-model MODEL        delete a model's files (your own models also leave the list)
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

from . import __version__

# On the Apple GPU, run any operation it doesn't support on the CPU instead of
# failing (some models, e.g. HTDemucs, use a few). Must be set before PyTorch loads.
os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")


def _progress_printer():
    started = time.perf_counter()
    tty = sys.stdout.isatty()

    def show(frac: float) -> None:
        elapsed = time.perf_counter() - started
        eta = elapsed / frac - elapsed if frac > 0 else 0
        bar = "#" * int(frac * 30)
        line = f"  [{bar:<30}] {frac * 100:5.1f}%  elapsed {elapsed:5.0f}s  left ~{eta:5.0f}s"
        sys.stdout.write(("\r" + line) if tty else (line + "\n"))
        if tty and frac >= 1:
            sys.stdout.write("\n")
        sys.stdout.flush()

    return show


def cmd_info(args) -> int:
    import platform

    import torch

    from . import devices, msst_bridge, paths

    print(f"CBL Stems {__version__}")
    print(f"Python {platform.python_version()}  |  PyTorch {torch.__version__}  |  {platform.platform()}")
    print(f"Separation code (vendor/msst): {msst_bridge.msst_version()}")
    print(f"Models folder: {paths.models_dir()}")
    print("Devices:")
    for name in devices.available():
        print(f"  - {name}: {devices.describe(devices.pick(name))}")
    print(f"Auto picks: {devices.pick('auto').type}")
    return 0


def cmd_models(args) -> int:
    from . import registry

    reg = registry.load()
    for m in reg.models.values():
        flag = "installed" if m.is_installed() else "not downloaded"
        default = "  (default)" if m.id == reg.default_id else ""
        size = f", ~{m.size_mb} MB" if m.size_mb else ""
        print(f"{m.id}{default}\n    {m.name} [{m.architecture}{size}] - {flag}")
        if m.stems:
            print(f"    stems: {', '.join(m.stems)}")
        if m.license:
            print(f"    licence: {m.license}")
    return 0


def cmd_download(args) -> int:
    from . import downloads, registry

    if args.model == "beat-this":
        from . import beats

        print(f"Beat tracker saved at {beats.ensure_checkpoint()}")
        return 0
    model = registry.load().get(args.model)
    downloads.fetch_model(model)
    return 0


def cmd_separate(args) -> int:
    from . import registry, separate

    song = Path(args.song).expanduser()
    if not song.is_file():
        print(f"File not found: {song}")
        return 1
    model = registry.load().get(args.model)
    report = separate.separate_file(
        song, model,
        device_pref=args.device,
        song_folder=Path(args.out).expanduser() if args.out else None,
        chunk_seconds=args.chunk_seconds,
        num_overlap=args.overlap,
        start=args.start,
        duration=args.duration,
        progress=_progress_printer(),
    )
    print()
    print(f"Separation took {report.separate_seconds:.1f} s for {report.audio_seconds:.1f} s of audio "
          f"({report.realtime_factor:.2f}x real time) on {report.device_name}.")
    print(f"Model load + audio read: {report.load_seconds:.1f} s")
    print(f"Stems add back to the mix within {report.residual_db:.1f} dB (lower is better; below -20 dB is good).")
    if report.gain_db < 0:
        print(f"Stems were turned down {abs(report.gain_db):.1f} dB to avoid clipping (noted in run.json).")
    return 0


def _find_song(name: str) -> str:
    """Accept a library folder name, a song title, or a path to a song folder."""
    from . import library

    p = Path(name).expanduser()
    if p.is_dir() and (p.parent == library.library_dir()):
        return p.name
    songs = library.list_songs()
    for s in songs:
        if name in (s["slug"], s["title"]) or library.slugify(name) == s["slug"]:
            return s["slug"]
    matches = [s for s in songs if name.lower() in s["title"].lower()]
    if len(matches) == 1:
        return matches[0]["slug"]
    raise KeyError(f"No single song matches '{name}'. Songs: " + ", ".join(s["title"] for s in songs))


def cmd_analyse(args) -> int:
    from . import analysis

    slug = _find_song(args.song)
    if args.compare_key:
        audio, source = analysis.key_audio(slug)
        print(f"Key from {source}:")
        profile = analysis.chroma_profile(audio)
        for name in analysis.PROFILES:
            k = analysis.key_from_profile(profile, name)
            print(f"  librosa + {name:<10} {k['name']:<10} (confidence {k['confidence']:.2f}, next: {k['alternative']})")
        try:
            for prof in ("bgate", "edma", "temperley", "krumhansl"):
                k = analysis.essentia_key(audio, profile=prof)
                print(f"  essentia {prof:<16} {k['name']:<10} (strength {k['strength']:.2f})")
        except ImportError:
            print("  (Essentia isn't installed. Run with:  uv run --with essentia cbl-stems analyse ... --compare-key)")
        return 0
    result = analysis.analyse(slug, args.device, progress=_progress_printer())
    t, k = result["tempo"] or {}, result["key"]
    print()
    print(f"{len(result['beats'])} beats, {len(result['downbeats'])} bars, in {result['seconds']} s on {result['device']}")
    if t:
        drift = "steady" if t["steady"] else f"moves between {t['min_bpm']:g} and {t['max_bpm']:g}"
        print(f"BPM {t['bpm']:g} ({drift}), {t['time_signature']}")
    print(f"Key {k['name']} (confidence {k['confidence']:.2f}; next: {k['alternative']}) from {k['source']}")
    return 0


def cmd_notes(args) -> int:
    from . import notes

    slug = _find_song(args.song)
    done = notes.transcribe(slug, args.stems or None, progress=_progress_printer())
    print()
    for stem in done:
        n = len(notes.read(slug, stem)["notes"])
        print(f"{stem}: {n} notes")
    return 0


def cmd_add_model(args) -> int:
    from . import downloads, msst_bridge, registry

    ckpt, cfg = Path(args.checkpoint).expanduser(), Path(args.config).expanduser()
    for p in (ckpt, cfg):
        if not p.is_file():
            print(f"File not found: {p}")
            return 1
    config = msst_bridge.load_config(args.architecture, cfg)
    stems = list(config.training.instruments)
    entry = registry.ModelEntry(
        id=args.id, name=args.name or args.id, architecture=args.architecture,
        checkpoint=registry.ModelFile(file=ckpt.name), config=registry.ModelFile(file=cfg.name),
        stems=stems, license=args.license or "", notes=args.notes or "", source="local",
    )
    downloads.import_local_files(entry, ckpt, cfg)
    registry.add_local(entry)
    print(f"Added '{entry.id}' ({', '.join(stems)}). Test it with:\n  cbl-stems separate SONG --model {entry.id}")
    return 0


def cmd_app(args) -> int:
    from . import server

    server.run(port=args.port, open_browser=not args.no_browser)
    return 0


def cmd_verify(args) -> int:
    from . import model_manager, registry

    reg = registry.load()
    ids = [args.model] if args.model else [m.id for m in reg.models.values() if m.is_installed()]
    if not ids:
        print("No models are downloaded.")
        return 0
    bad = 0
    for mid in ids:
        res = model_manager.verify(mid)
        for f in res["files"]:
            state = "missing" if f.get("missing") else ("OK" if f["ok"] else "DOESN'T MATCH")
            print(f"{mid}: {f['file']}: {state}")
        bad += not res["ok"]
    return 1 if bad else 0


def cmd_delete_model(args) -> int:
    from . import model_manager, registry

    model = registry.load().get(args.model)
    if not args.yes:
        answer = input(f"Delete the files of {model.name} ({model.folder()})? [y/N] ")
        if answer.strip().lower() not in ("y", "yes"):
            print("Nothing deleted.")
            return 1
    res = model_manager.delete(args.model)
    print(f"Deleted {res['freed_mb']:.0f} MB." + (" Removed from the list." if res["removed_from_list"] else ""))
    return 0


def cmd_set_default(args) -> int:
    from . import registry

    registry.load().get(args.model)  # validates the id
    registry.set_default(args.model)
    print(f"Default model is now '{args.model}'.")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="cbl-stems", description="CBL Stems: local stem separation")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True)

    ap = sub.add_parser("app", help="start the browser app")
    ap.add_argument("--port", type=int, default=8765, help="port to use (default 8765, or the next free one)")
    ap.add_argument("--no-browser", action="store_true", help="don't open the browser automatically")
    ap.set_defaults(fn=cmd_app)

    sub.add_parser("info", help="show devices and versions").set_defaults(fn=cmd_info)
    sub.add_parser("models", help="list models").set_defaults(fn=cmd_models)

    d = sub.add_parser("download", help="download a model")
    d.add_argument("model", nargs="?", help="model id (default model if omitted), or beat-this for the beat tracker")
    d.set_defaults(fn=cmd_download)

    s = sub.add_parser("separate", help="split a song into stems")
    s.add_argument("song")
    s.add_argument("--model", help="model id (default model if omitted)")
    s.add_argument("--device", default="auto", choices=["auto", "cuda", "mps", "cpu"])
    s.add_argument("--out", help="song folder (default data/library/<song-name>)")
    s.add_argument("--start", type=float, default=0.0, help="start at this many seconds")
    s.add_argument("--duration", type=float, help="only process this many seconds (good for quick tests)")
    s.add_argument("--chunk-seconds", type=float, help="override chunk length (smaller = less memory)")
    s.add_argument("--overlap", type=int, help="override overlap (2 = default, 4 = smoother but 2x slower)")
    s.set_defaults(fn=cmd_separate)

    an = sub.add_parser("analyse", aliases=["analyze"], help="find beats, BPM and key of a library song")
    an.add_argument("song", help="the song's name or folder in the library")
    an.add_argument("--device", default="auto", choices=["auto", "cuda", "mps", "cpu"])
    an.add_argument("--compare-key", action="store_true", help="print the key from every method (no file written)")
    an.set_defaults(fn=cmd_analyse)

    nt = sub.add_parser("notes", help="find the notes of a library song's stems (for the piano roll)")
    nt.add_argument("song", help="the song's name or folder in the library")
    nt.add_argument("stems", nargs="*", help="which stems (default: all except drums)")
    nt.set_defaults(fn=cmd_notes)

    a = sub.add_parser("add-model", help="add your own model files")
    a.add_argument("--id", required=True, help="short id, e.g. my-new-roformer")
    a.add_argument("--architecture", required=True, help="e.g. bs_roformer, mel_band_roformer")
    a.add_argument("--checkpoint", required=True, help=".ckpt file")
    a.add_argument("--config", required=True, help=".yaml file")
    a.add_argument("--name")
    a.add_argument("--license")
    a.add_argument("--notes")
    a.set_defaults(fn=cmd_add_model)

    v = sub.add_parser("verify", help="check downloaded model files against their checksums")
    v.add_argument("model", nargs="?", help="model id (default: every downloaded model)")
    v.set_defaults(fn=cmd_verify)

    dm = sub.add_parser("delete-model", help="delete a model's files")
    dm.add_argument("model")
    dm.add_argument("-y", "--yes", action="store_true", help="don't ask first")
    dm.set_defaults(fn=cmd_delete_model)

    sd = sub.add_parser("set-default", help="choose the default model")
    sd.add_argument("model")
    sd.set_defaults(fn=cmd_set_default)

    args = p.parse_args(argv)
    try:
        return args.fn(args)
    except KeyboardInterrupt:
        print("\nStopped.")
        return 130
    except (RuntimeError, KeyError) as e:
        print(f"\nError: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
