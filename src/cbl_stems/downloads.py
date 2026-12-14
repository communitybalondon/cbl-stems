"""Download model files with resume, mirrors and sha256 checks."""

from __future__ import annotations

import hashlib
import shutil
import sys
import urllib.error
import urllib.request
from pathlib import Path

from . import registry
from .registry import ModelEntry, ModelFile

CHUNK = 1024 * 1024


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(CHUNK):
            h.update(block)
    return h.hexdigest()


def download_url(url: str, dest: Path) -> None:
    """Download to dest (resumes a half-finished .part file)."""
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
        last_shown = -1.0
        tty = sys.stdout.isatty()
        with open(part, "ab" if resumed else "wb") as f:
            while block := resp.read(CHUNK):
                f.write(block)
                done += len(block)
                # Redraw one line in a terminal; otherwise print every 10%.
                pct = done / total * 100 if total else 0.0
                step = 0.5 if tty else 10.0
                if total and pct - last_shown < step and done < total:
                    continue
                last_shown = pct
                text = f"  {dest.name}: {done / 1e6:7.1f} / {total / 1e6:.1f} MB" if total else f"  {dest.name}: {done / 1e6:7.1f} MB"
                sys.stdout.write(("\r" if tty else "") + text + ("" if tty else "\n"))
                sys.stdout.flush()
    if sys.stdout.isatty():
        sys.stdout.write("\n")
    part.replace(dest)


def verify(model: ModelEntry, mf: ModelFile, path: Path) -> str:
    """Check a file's sha256 against the registry, or the hash recorded the first time.

    Returns the hash. Raises if it doesn't match.
    """
    key = f"{model.id}/{mf.file}"
    actual = sha256_of(path)
    expected = mf.sha256 or registry.recorded_checksums().get(key, "")
    if expected and actual.lower() != expected.lower():
        raise RuntimeError(
            f"Checksum mismatch for {path.name}.\n  expected {expected}\n  got      {actual}\n"
            "The file may be corrupt or was replaced upstream. Delete it and download again, "
            "or update the hash if you know the new file is right."
        )
    if not expected:
        registry.record_checksum(key, actual)
    return actual


def fetch_file(model: ModelEntry, mf: ModelFile) -> Path:
    dest = model.folder() / mf.file
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file():
        verify(model, mf, dest)
        print(f"  {mf.file}: already downloaded")
        return dest
    if not mf.urls:
        raise RuntimeError(f"No download URL for {mf.file}. Add it with `cbl-stems add-model` instead.")
    errors = []
    for url in mf.urls:
        try:
            print(f"  from {url}")
            download_url(url, dest)
            verify(model, mf, dest)
            return dest
        except (urllib.error.URLError, OSError, RuntimeError) as e:
            errors.append(f"{url}: {e}")
            print(f"  failed: {e}")
            if dest.exists():
                dest.unlink()
    raise RuntimeError(f"Couldn't download {mf.file}:\n  " + "\n  ".join(errors))


def fetch_model(model: ModelEntry) -> None:
    print(f"Downloading {model.name} into {model.folder()}")
    fetch_file(model, model.config)
    fetch_file(model, model.checkpoint)
    print("Done.")


def import_local_files(model: ModelEntry, checkpoint_src: Path, config_src: Path) -> None:
    """Copy user-supplied files into the models folder and record their hashes."""
    model.folder().mkdir(parents=True, exist_ok=True)
    for src, mf in ((config_src, model.config), (checkpoint_src, model.checkpoint)):
        dest = model.folder() / mf.file
        if src.resolve() != dest.resolve():
            shutil.copy2(src, dest)
        mf.sha256 = verify(model, mf, dest)
