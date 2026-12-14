"""Download model files with resume, mirrors and sha256 checks.

Used by the command line (prints progress) and by the app's download jobs
(reports progress and can be cancelled; a cancelled download keeps its .part
file, so starting it again carries on where it stopped).
"""

from __future__ import annotations

import hashlib
import shutil
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

from . import registry
from .registry import ModelEntry, ModelFile

CHUNK = 1024 * 1024

# progress(done_bytes, total_bytes or None, file name)
Progress = Callable[[int, int | None, str], None]


class Cancelled(Exception):
    pass


def sha256_of(path: Path, should_cancel: Callable[[], bool] | None = None) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(CHUNK):
            h.update(block)
            if should_cancel and should_cancel():
                raise Cancelled()
    return h.hexdigest()


def _print_progress() -> Progress:
    """Command-line progress: one redrawn line in a terminal, otherwise every 10%."""
    tty = sys.stdout.isatty()
    last = [-1.0]

    def show(done: int, total: int | None, name: str) -> None:
        pct = done / total * 100 if total else 0.0
        step = 0.5 if tty else 10.0
        if total and pct - last[0] < step and done < total:
            return
        last[0] = pct
        text = f"  {name}: {done / 1e6:7.1f} / {total / 1e6:.1f} MB" if total else f"  {name}: {done / 1e6:7.1f} MB"
        sys.stdout.write(("\r" if tty else "") + text + ("" if tty else "\n"))
        if tty and total and done >= total:
            sys.stdout.write("\n")
        sys.stdout.flush()

    return show


def download_url(url: str, dest: Path, progress: Progress | None = None,
                 should_cancel: Callable[[], bool] | None = None) -> None:
    """Download to dest (resumes a half-finished .part file)."""
    progress = progress or _print_progress()
    part = dest.with_name(dest.name + ".part")
    have = part.stat().st_size if part.exists() else 0
    req = urllib.request.Request(url, headers={"User-Agent": "cbl-stems"})
    if have:
        req.add_header("Range", f"bytes={have}-")
    with urllib.request.urlopen(req, timeout=60) as resp:
        resumed = have and resp.status == 206
        if not resumed:
            have = 0
        total = resp.headers.get("Content-Length")
        total = int(total) + have if total else None
        done = have
        with open(part, "ab" if resumed else "wb") as f:
            while block := resp.read(CHUNK):
                f.write(block)
                done += len(block)
                progress(done, total, dest.name)
                if should_cancel and should_cancel():
                    raise Cancelled()
    part.replace(dest)


def check(model: ModelEntry, mf: ModelFile, path: Path, should_cancel=None) -> tuple[bool, str, str]:
    """Compare a file with the hash it should have. Returns (ok, actual, expected).

    `expected` is the registry's sha256, else the one recorded at first download,
    else the registry's sha256 prefix, else "" (nothing to compare with yet).
    """
    actual = sha256_of(path, should_cancel)
    expected = mf.sha256 or registry.recorded_checksums().get(f"{model.id}/{mf.file}", "")
    if expected:
        return actual.lower() == expected.lower(), actual, expected
    if mf.sha256_prefix:
        return actual.lower().startswith(mf.sha256_prefix.lower()), actual, mf.sha256_prefix + "…"
    return True, actual, ""


def verify(model: ModelEntry, mf: ModelFile, path: Path, should_cancel=None) -> str:
    """Check a file's sha256 against the registry, or the hash recorded the first time.

    Returns the hash. Raises if it doesn't match. Records it if nothing was known yet.
    """
    ok, actual, expected = check(model, mf, path, should_cancel)
    if not ok:
        raise RuntimeError(
            f"Checksum mismatch for {path.name}.\n  expected {expected}\n  got      {actual}\n"
            "The file may be corrupt or was replaced upstream. Delete it and download again, "
            "or update the hash if you know the new file is right."
        )
    if not mf.sha256 and not registry.recorded_checksums().get(f"{model.id}/{mf.file}"):
        registry.record_checksum(f"{model.id}/{mf.file}", actual)
    return actual


def fetch_file(model: ModelEntry, mf: ModelFile, progress: Progress | None = None,
               should_cancel=None, log: Callable[[str], None] = print) -> Path:
    dest = model.folder() / mf.file
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file():
        verify(model, mf, dest, should_cancel)
        log(f"  {mf.file}: already downloaded")
        return dest
    if not mf.urls:
        raise RuntimeError(f"No download link for {mf.file}. Add the file yourself instead (Models > Add a model).")
    errors = []
    for i, url in enumerate(mf.urls):
        try:
            log(f"  from {url}" if i == 0 else f"  trying the mirror: {url}")
            download_url(url, dest, progress, should_cancel)
            verify(model, mf, dest, should_cancel)
            return dest
        except Cancelled:
            raise
        except (urllib.error.URLError, OSError, RuntimeError) as e:
            errors.append(f"{url}: {e}")
            log(f"  failed: {e}")
            if dest.exists():  # downloaded but wrong: start that file again
                dest.unlink()
            # (a .part file is kept: the mirror serves the same file, so it carries on from there)
    raise RuntimeError(f"Couldn't download {mf.file}:\n  " + "\n  ".join(errors))


def fetch_model(model: ModelEntry, progress: Progress | None = None, should_cancel=None,
                log: Callable[[str], None] = print) -> None:
    log(f"Downloading {model.name} into {model.folder()}")
    fetch_file(model, model.config, progress, should_cancel, log)
    fetch_file(model, model.checkpoint, progress, should_cancel, log)
    log("Done.")


def import_local_files(model: ModelEntry, checkpoint_src: Path, config_src: Path, move: bool = False) -> None:
    """Put user-supplied files into the models folder and record their hashes."""
    model.folder().mkdir(parents=True, exist_ok=True)
    for src, mf in ((config_src, model.config), (checkpoint_src, model.checkpoint)):
        dest = model.folder() / mf.file
        if src.resolve() != dest.resolve():
            if move:
                shutil.move(str(src), dest)
            else:
                shutil.copy2(src, dest)
        mf.sha256 = verify(model, mf, dest)
