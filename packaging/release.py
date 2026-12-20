"""Sign and publish a release, so the installed apps can update themselves.

    uv run python packaging/release.py keygen    # once: make the release key
    uv run python packaging/release.py           # publish the version in pyproject.toml

keygen makes the release key: the secret half stays on this computer
(~/.config/cbl-stems/release-key, readable only by you); the public half goes into
src/cbl_stems/update_key.txt, which is built into the app. Only updates signed with the
secret half are installed. Keep a copy of the secret key somewhere safe (a password
manager): without it, apps built with this key can't be updated any more, and everyone
would have to install the next version by hand.

Publishing takes from dist/ (made by packaging/build.py): the update package, the Mac app,
the Windows installer and the release notes. It writes dist/latest.json (signed) and
publishes them all as release v<version> of the public repo communitybalondon/cbl-stems-releases
(making the repo the first time), with GitHub's command-line tool `gh` (signed in once with
`gh auth login`). The apps see it within a few hours, or straight away with "Check now".

Use --replace to publish the same version again (it deletes the existing release first).
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cbl_stems import ed25519  # noqa: E402
from cbl_stems.updates import APP_ID, RELEASES_REPO, canonical, verify_manifest  # noqa: E402

DIST = ROOT / "dist"
PUBLIC_KEY_FILE = ROOT / "src" / "cbl_stems" / "update_key.txt"
SECRET_KEY_FILE = Path(os.environ.get("CBL_STEMS_RELEASE_KEY", Path.home() / ".config" / "cbl-stems" / "release-key"))
MIN_LAUNCHER = 1  # raise when an update needs a newer launcher (packaging/launcher.py LAUNCHER_API)


def say(msg: str) -> None:
    print(msg, flush=True)


def version() -> str:
    m = re.search(r'^version = "([^"]+)"', (ROOT / "pyproject.toml").read_text(), re.M)
    assert m
    return m.group(1)


def keygen() -> int:
    if SECRET_KEY_FILE.exists():
        raise SystemExit(f"There's a release key already ({SECRET_KEY_FILE}). Not making another: apps built with "
                         "the current one would stop accepting updates.")
    secret = ed25519.new_secret()
    SECRET_KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(SECRET_KEY_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(secret.hex() + "\n")
    PUBLIC_KEY_FILE.write_text(ed25519.public_key(secret).hex() + "\n")
    say(f"Release key made.\n  secret (keep it safe, never share it): {SECRET_KEY_FILE}\n"
        f"  public (built into the app):          {PUBLIC_KEY_FILE}\n"
        "Back up the secret key now, e.g. in a password manager: open the file, copy the line.")
    return 0


def secret_key() -> bytes:
    try:
        secret = bytes.fromhex(SECRET_KEY_FILE.read_text().strip())
    except (OSError, ValueError):
        raise SystemExit(f"No release key at {SECRET_KEY_FILE}. Make one with `uv run python packaging/release.py keygen` "
                         "(only once), or put your backed-up key there.") from None
    if len(secret) != 32:
        raise SystemExit(f"{SECRET_KEY_FILE} doesn't hold a release key")
    return secret


def gh(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    exe = shutil.which("gh")
    if not exe:
        raise SystemExit("GitHub's command-line tool `gh` isn't installed (Mac: brew install gh)")
    return subprocess.run([exe, *args], text=True, capture_output=not check or args[:1] == ("api",), check=check)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def manifest(ver: str, update: Path, notes: str, secret: bytes) -> dict:
    base = f"https://github.com/{RELEASES_REPO}/releases/download/v{ver}"
    signed = {
        "app": APP_ID, "version": ver, "date": dt.date.today().isoformat(), "notes": notes.strip(),
        "min_launcher": MIN_LAUNCHER,
        "update": {"url": f"{base}/{update.name}", "sha256": sha256(update), "size": update.stat().st_size},
        "installers": {"mac": f"{base}/CBL-Stems-{ver}-mac.zip", "windows": f"{base}/CBL-Stems-{ver}-windows-setup.exe"},
    }
    return {"signed": signed, "signature": ed25519.sign(secret, canonical(signed)).hex()}


def publish(replace: bool) -> int:
    ver = version()
    files = {k: DIST / f"CBL-Stems-{ver}-{k}" for k in ("update.zip", "mac.zip", "windows-setup.exe", "notes.md")}
    missing = [p.name for p in files.values() if not p.is_file()]
    if missing:
        raise SystemExit(f"Not in dist/: {', '.join(missing)}. Build {ver} first (packaging/build.py).")
    secret = secret_key()
    public = ed25519.public_key(secret)
    with zipfile.ZipFile(files["update.zip"]) as z:
        build = json.loads(z.read("build.json"))
        built_key = z.read("src/cbl_stems/update_key.txt").decode().strip()
    if build.get("version") != ver:
        raise SystemExit(f"The update package in dist/ is {build.get('version')}, not {ver}: build again.")
    if built_key != public.hex():
        raise SystemExit("This build has a different public key than your release key: the apps would refuse its "
                         "updates. Check src/cbl_stems/update_key.txt and build again.")

    doc = manifest(ver, files["update.zip"], files["notes.md"].read_text(encoding="utf-8"), secret)
    verify_manifest(doc, public)  # the same check the apps make
    latest = DIST / "latest.json"
    latest.write_text(json.dumps(doc, indent=2) + "\n")
    say(f"Signed dist/latest.json for {ver}")

    if gh("auth", "status", check=False).returncode != 0:
        raise SystemExit("gh isn't signed in to GitHub: run `gh auth login` first.")
    if gh("repo", "view", RELEASES_REPO, "--json", "name", check=False).returncode != 0:
        say(f"Making the public repo {RELEASES_REPO} (it only holds releases)")
        gh("repo", "create", RELEASES_REPO, "--public", "--add-readme",
           "--description", "Releases of CBL Stems (installers and app updates). The code is private.")
    tag = f"v{ver}"
    if gh("release", "view", tag, "--repo", RELEASES_REPO, check=False).returncode == 0:
        if not replace:
            raise SystemExit(f"{tag} is published already. Bump the version, or use --replace to publish it again.")
        say(f"Deleting the existing {tag}")
        gh("release", "delete", tag, "--repo", RELEASES_REPO, "--yes", "--cleanup-tag")
    say(f"Publishing {tag} to https://github.com/{RELEASES_REPO}")
    gh("release", "create", tag, "--repo", RELEASES_REPO, "--title", f"CBL Stems {ver}", "--latest",
       "--notes-file", str(files["notes.md"]),
       str(files["update.zip"]), str(files["mac.zip"]), str(files["windows-setup.exe"]), str(latest))
    say(f"Done. The apps will offer {ver} within a few hours (or now, with Check now in the Library).")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", nargs="?", choices=["publish", "keygen"], default="publish")
    ap.add_argument("--replace", action="store_true", help="publish this version again")
    args = ap.parse_args()
    return keygen() if args.command == "keygen" else publish(args.replace)


if __name__ == "__main__":
    sys.exit(main())
