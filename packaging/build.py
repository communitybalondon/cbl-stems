"""Build the Mac app and the Windows installer into dist/.

    uv run python packaging/build.py            # both
    uv run python packaging/build.py --mac      # just the Mac app (.zip)
    uv run python packaging/build.py --windows  # just the Windows installer (needs makensis:
                                                #   Mac: brew install makensis; Linux: apt install nsis)

Every build also makes the update package (CBL-Stems-<v>-update.zip: the app's code, what
the app downloads to update itself) and the release notes (CBL-Stems-<v>-notes.md, from
packaging/release-notes.md). packaging/release.py signs and publishes them.

What goes in: the bundled `uv` (downloaded from its GitHub release, checksum checked),
the app's code (src/ with the built browser app, vendor/msst, models/registry.yaml,
pyproject.toml, uv.lock) and packaging/launcher.py. No Python, no packages, no models:
the launcher installs those on first start (see launcher.py).

Before building: commit uv.lock after running the app once (`uv run cbl-stems app`),
so the lock matches pyproject.toml; this script checks that.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import time
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGING = ROOT / "packaging"
BUILD = ROOT / "build"
DIST = ROOT / "dist"
UV_VERSION = "0.11.32"
UV_ASSETS = {
    "mac": "uv-aarch64-apple-darwin.tar.gz",
    "windows": "uv-x86_64-pc-windows-msvc.zip",
}
APP_NAME = "CBL Stems"
BUNDLE_ID = "org.communitybalondon.cbl-stems"


def say(msg: str) -> None:
    print(msg, flush=True)


# --- checks ----------------------------------------------------------------------------------
def version() -> str:
    m = re.search(r'^version = "([^"]+)"', (ROOT / "pyproject.toml").read_text(), re.M)
    assert m, "no version in pyproject.toml"
    return m.group(1)


def git(*args: str) -> str:
    try:
        return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True,
                              check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def build_id(ver: str) -> str:
    commit = git("rev-parse", "--short", "HEAD") or "nogit"
    dirty = "-changed" if git("status", "--porcelain", "--untracked-files=no") else ""
    return f"{ver}+{commit}{dirty}.{time.strftime('%Y%m%d%H%M')}"


def _names(reqs: list[str]) -> set[str]:
    return {re.split(r"[<>=!~;\[ ]", r.strip(), maxsplit=1)[0].lower().replace("_", "-") for r in reqs if r.strip()}


def check_lock() -> None:
    """uv.lock must list the same dependencies as pyproject.toml (the app installs from the lock)."""
    py = (ROOT / "pyproject.toml").read_text()
    block = re.search(r"^dependencies = \[(.*?)^\]", py, re.S | re.M)
    wanted = _names(re.findall(r'"([^"]+)"', block.group(1))) if block else set()
    lock = (ROOT / "uv.lock").read_text()
    m = re.search(r'\[\[package\]\]\nname = "cbl-stems".*?\[package\.metadata\]\nrequires-dist = \[(.*?)\n\]', lock, re.S)
    locked = _names(re.findall(r'name = "([^"]+)"', m.group(1))) if m else set()
    missing, extra = wanted - locked, locked - wanted - {"pytest", "httpx"}
    if missing or extra:
        raise SystemExit(
            "uv.lock doesn't match pyproject.toml"
            + (f" (missing: {', '.join(sorted(missing))})" if missing else "")
            + (f" (no longer needed: {', '.join(sorted(extra))})" if extra else "")
            + ".\nRun the app once (`uv run cbl-stems app`) or `uv lock`, commit uv.lock, then build again."
        )
    if not all((ROOT / "src" / "cbl_stems" / d / "index.html").is_file() for d in ("web", "web_player")):
        raise SystemExit("The browser app isn't built: cd ui && npm install && npm run build")


# --- uv ----------------------------------------------------------------------------------------
def fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "cbl-stems-build"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


def uv_binary(platform: str) -> bytes:
    """The uv executable for `platform`, from its GitHub release (cached in build/cache)."""
    asset = UV_ASSETS[platform]
    cache = BUILD / "cache" / f"{UV_VERSION}-{asset}"
    cache.parent.mkdir(parents=True, exist_ok=True)
    if not cache.is_file():
        base = f"https://github.com/astral-sh/uv/releases/download/{UV_VERSION}/{asset}"
        say(f"Downloading uv {UV_VERSION} for {platform}")
        data = fetch(base)
        expected = fetch(base + ".sha256").decode().split()[0]
        if hashlib.sha256(data).hexdigest() != expected:
            raise SystemExit(f"Checksum mismatch for {asset}")
        cache.write_bytes(data)
    data = cache.read_bytes()
    if asset.endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            return z.read(next(n for n in z.namelist() if n.endswith("uv.exe")))
    with tarfile.open(fileobj=io.BytesIO(data)) as t:
        member = next(m for m in t.getmembers() if m.name.endswith("/uv"))
        return t.extractfile(member).read()


# --- the app's code ----------------------------------------------------------------------------
def stage_code(dest: Path, ver: str, bid: str) -> None:
    """The code the launcher installs from: same layout as the repo."""
    if dest.exists():
        shutil.rmtree(dest)
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", ".git", ".github", ".DS_Store", "*.egg-info")
    dest.mkdir(parents=True)
    for name in ("pyproject.toml", "uv.lock", "README.md"):
        shutil.copy2(ROOT / name, dest / name)
    shutil.copytree(ROOT / "src", dest / "src", ignore=ignore)
    shutil.copytree(ROOT / "models", dest / "models", ignore=ignore)
    shutil.copytree(ROOT / "vendor" / "msst", dest / "vendor" / "msst", ignore=ignore)
    msst_commit = git("-C", "vendor/msst", "rev-parse", "HEAD")
    if msst_commit:
        (dest / "vendor" / "msst" / ".cbl-msst-commit").write_text(msst_commit + "\n")
    shutil.copy2(PACKAGING / "launcher.py", dest / "launcher.py")
    (dest / "build.json").write_text(json.dumps({"version": ver, "build_id": bid}, indent=2) + "\n")


# --- the update package and its notes ---------------------------------------------------------
def build_update(ver: str, bid: str) -> Path:
    say("Building the update package")
    root = BUILD / "update"
    stage_code(root, ver, bid)
    DIST.mkdir(exist_ok=True)
    out = DIST / f"CBL-Stems-{ver}-update.zip"
    with zipfile.ZipFile(out, "w") as z:
        for p in sorted(root.rglob("*")):
            if p.is_file():
                zip_add(z, p, p.relative_to(root).as_posix())
    say(f"  dist/{out.name} ({out.stat().st_size / 1e6:.1f} MB)")
    return out


def release_notes(ver: str) -> str:
    """This version's section of packaging/release-notes.md ("## 0.9.1" up to the next "## ")."""
    text = (PACKAGING / "release-notes.md").read_text(encoding="utf-8")
    m = re.search(rf"^## {re.escape(ver)}[^\n]*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    if not m or not m.group(1).strip():
        raise SystemExit(f"packaging/release-notes.md has no section for {ver}: add one (## {ver})")
    return m.group(1).strip() + "\n"


def check_update_key() -> None:
    key = ROOT / "src" / "cbl_stems" / "update_key.txt"
    if not key.is_file() or len(key.read_text().strip()) != 64:
        raise SystemExit("src/cbl_stems/update_key.txt is missing: run `uv run python packaging/release.py keygen` "
                         "once (on the computer that publishes releases), then build again.")


# --- Mac -----------------------------------------------------------------------------------------
MAC_START = """#!/bin/bash
# CBL Stems: start the launcher (app/launcher.py) with the uv inside this app.
RES="$(cd "$(dirname "$0")/../Resources" && pwd)"
APP="$(cd "$RES/../.." && pwd)"
SUPPORT="$HOME/Library/Application Support/CBL Stems"
mkdir -p "$SUPPORT/logs"
# A downloaded app is marked "quarantined". Once you've chosen to open it, clear the mark
# from its own files too, so macOS doesn't ask again about the uv tool inside it.
xattr -dr com.apple.quarantine "$APP" 2>/dev/null
if [ ! -d "$SUPPORT/env" ]; then
  # The very first start downloads Python before any window can show: say so (closes by itself).
  osascript -e 'display dialog "CBL Stems is getting ready for the first time.\n\nIts window opens in a minute or two and shows the rest of the set-up (5-15 minutes, depending on the internet)." buttons {"OK"} default button 1 with title "CBL Stems" giving up after 90' >/dev/null 2>&1 &
fi
export UV_PYTHON_PREFERENCE=only-managed
# Start the launcher in the background and finish straight away. If this script kept running,
# macOS would treat it as the open app, and opening CBL Stems again would fail with
# "The application is not open anymore" (a script can't answer macOS's "reopen" message).
# The launcher itself makes sure only one copy runs (a second open just shows the browser).
nohup "$RES/uv" run --no-project --python 3.13 --quiet "$RES/app/launcher.py" >>"$SUPPORT/logs/start.log" 2>&1 </dev/null &
disown
exit 0
"""

INFO_PLIST = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>{name}</string>
  <key>CFBundleDisplayName</key><string>{name}</string>
  <key>CFBundleIdentifier</key><string>{bundle_id}</string>
  <key>CFBundleExecutable</key><string>{name}</string>
  <key>CFBundleIconFile</key><string>icon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>{version}</string>
  <key>CFBundleVersion</key><string>{version}</string>
  <key>LSMinimumSystemVersion</key><string>12.0</string>
  <key>LSUIElement</key><true/>
  <key>NSHighResolutionCapable</key><true/>
</dict>
</plist>
"""

MAC_README = """CBL Stems {version} for Mac (Apple Silicon: M1 or newer)

1. Drag "CBL Stems" into your Applications folder.
2. Open it. The first time, macOS says it can't check the app (it isn't from the App Store):
   - macOS 15 (Sequoia) and newer: click Done, then open System Settings > Privacy & Security,
     scroll down to "CBL Stems was blocked" and click Open Anyway (then Open).
   - Older macOS: right-click (or Control-click) the app, choose Open, then Open again.
   You only do this once.
3. Your browser opens and CBL Stems sets itself up (5-15 minutes the first time: it
   downloads Python and the audio packages, about 1 GB). Then the Welcome page guides you.

CBL Stems opens in its own window if Google Chrome (or Edge/Brave) is installed, otherwise
in your browser. Songs are kept in Documents/CBL Stems. To stop CBL Stems, close its window
(or press Quit); a separation that's still running finishes first. To open it again, open the app.

Updates: CBL Stems checks for new versions itself and shows an Update button in the Library.
You can also replace the app in Applications with a newer one. Your songs and models stay.
"""


def zip_add(z: zipfile.ZipFile, path: Path, arc: str) -> None:
    info = zipfile.ZipInfo(arc, time.localtime(path.stat().st_mtime)[:6])
    mode = path.stat().st_mode
    info.external_attr = (stat.S_IFREG | (0o755 if mode & 0o111 else 0o644)) << 16
    info.compress_type = zipfile.ZIP_DEFLATED
    z.writestr(info, path.read_bytes())


def build_mac(ver: str, bid: str) -> Path:
    say("Building the Mac app")
    root = BUILD / "mac"
    if root.exists():
        shutil.rmtree(root)
    app = root / f"{APP_NAME}.app" / "Contents"
    (app / "MacOS").mkdir(parents=True)
    (app / "Resources").mkdir()
    (app / "Info.plist").write_text(INFO_PLIST.format(name=APP_NAME, bundle_id=BUNDLE_ID, version=ver))
    start = app / "MacOS" / APP_NAME
    start.write_text(MAC_START)
    start.chmod(0o755)
    uv = app / "Resources" / "uv"
    uv.write_bytes(uv_binary("mac"))
    uv.chmod(0o755)
    shutil.copy2(PACKAGING / "assets" / "icon.icns", app / "Resources" / "icon.icns")
    stage_code(app / "Resources" / "app", ver, bid)
    (root / "Read me first.txt").write_text(MAC_README.format(version=ver))

    DIST.mkdir(exist_ok=True)
    out = DIST / f"CBL-Stems-{ver}-mac.zip"
    with zipfile.ZipFile(out, "w") as z:
        for p in sorted(root.rglob("*")):
            if p.is_file():
                zip_add(z, p, str(p.relative_to(root)))
    say(f"  {out.relative_to(ROOT)} ({out.stat().st_size / 1e6:.0f} MB)")
    return out


# --- Windows -------------------------------------------------------------------------------------
def makensis() -> str:
    found = shutil.which("makensis")
    if not found:
        raise SystemExit("makensis wasn't found. Mac: brew install makensis; Linux: apt install nsis")
    return found


def build_windows(ver: str, bid: str) -> Path:
    say("Building the Windows installer")
    nsis = makensis()
    root = BUILD / "windows"
    if root.exists():
        shutil.rmtree(root)
    files = root / "files"
    files.mkdir(parents=True)
    (files / "uv.exe").write_bytes(uv_binary("windows"))
    shutil.copy2(PACKAGING / "assets" / "icon.ico", files / "icon.ico")
    stage_code(files / "app", ver, bid)
    nums = (re.findall(r"\d+", ver) + ["0", "0", "0", "0"])[:4]
    defines = {"VERSION": ver, "VERSION4": ".".join(nums), "FILES": str(files), "ICON": str(files / "icon.ico")}

    def run(script: str, out: Path) -> None:
        args = [nsis, "-V2", *[f"-D{k}={v}" for k, v in {**defines, "OUT": str(out)}.items()],
                str(PACKAGING / "windows" / script)]
        subprocess.run(args, check=True)

    run("launch.nsi", files / f"{APP_NAME}.exe")      # the small program the shortcuts start
    DIST.mkdir(exist_ok=True)
    out = DIST / f"CBL-Stems-{ver}-windows-setup.exe"
    run("installer.nsi", out)
    say(f"  {out.relative_to(ROOT)} ({out.stat().st_size / 1e6:.0f} MB)")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mac", action="store_true")
    ap.add_argument("--windows", action="store_true")
    ap.add_argument("--skip-lock-check", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args()
    both = not (args.mac or args.windows)
    if not args.skip_lock_check:
        check_lock()
    check_update_key()
    ver = version()
    notes = release_notes(ver)
    bid = build_id(ver)
    say(f"CBL Stems {ver} (build {bid})")
    build_update(ver, bid)
    (DIST / f"CBL-Stems-{ver}-notes.md").write_text(notes, encoding="utf-8")
    if both or args.mac:
        build_mac(ver, bid)
    if both or args.windows:
        build_windows(ver, bid)
    return 0


if __name__ == "__main__":
    sys.exit(main())
