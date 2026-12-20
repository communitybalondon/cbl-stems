"""Updates for the packaged app: check for a newer version, download it, check it, stage it.

Releases are published (packaging/release.py) to the public repo
communitybalondon/cbl-stems-releases. Each release has:

  latest.json                    what's new, the update's checksum, signed with the release key
  CBL-Stems-<v>-update.zip       the app's code (what the launcher copies into its app folder)
  CBL-Stems-<v>-mac.zip / -windows-setup.exe   full installers

The app downloads latest.json, checks its signature against the public key in
update_key.txt, and only offers a version newer than its own. "Update" downloads the zip,
checks its SHA-256 against the signed one, unpacks it into <support>/updates/<v>/ and writes
ready.json last. The launcher (packaging/launcher.py) installs it at the next start or
restart; if that fails it goes back to the previous version and records the failure in
updates/failed.json, which the app shows.

Only in the packaged app (the launcher says where updates go and what it supports); in a
git checkout you update with `git pull`.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

from . import __version__, ed25519

RELEASES_REPO = "communitybalondon/cbl-stems-releases"
FEED = f"https://github.com/{RELEASES_REPO}/releases/latest/download/latest.json"
RELEASES_PAGE = f"https://github.com/{RELEASES_REPO}/releases/latest"
KEY_FILE = Path(__file__).with_name("update_key.txt")
APP_ID = "cbl-stems"
CHECK_EVERY = 6 * 3600      # seconds between checks while the app is open
FIRST_CHECK_AFTER = 8       # seconds after the start (let the app settle first)
MAX_UPDATE_BYTES = 200_000_000
TIMEOUT = 20


class UpdateError(Exception):
    pass


def version_key(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", v or ""))


def public_key() -> bytes | None:
    try:
        key = bytes.fromhex(KEY_FILE.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
    return key if len(key) == 32 else None


def canonical(signed: dict) -> bytes:
    """The exact bytes the release key signs."""
    return json.dumps(signed, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def verify_manifest(doc: object, key: bytes) -> dict:
    """The signed part of latest.json, if the signature is the release key's."""
    if not isinstance(doc, dict) or not isinstance(doc.get("signed"), dict):
        raise UpdateError("the update information isn't in the expected form")
    try:
        sig = bytes.fromhex(str(doc.get("signature", "")))
    except ValueError:
        sig = b""
    signed = doc["signed"]
    if not ed25519.verify(key, canonical(signed), sig):
        raise UpdateError("the update information isn't signed with CBL Stems' release key, so it was ignored")
    if signed.get("app") != APP_ID or not version_key(str(signed.get("version", ""))):
        raise UpdateError("the update information is for something else")
    upd = signed.get("update")
    if not isinstance(upd, dict) or not str(upd.get("url", "")).startswith("https://") \
            or not re.fullmatch(r"[0-9a-f]{64}", str(upd.get("sha256", ""))) or not isinstance(upd.get("size"), int):
        raise UpdateError("the update information has no usable download")
    return signed


def platform_name() -> str:
    return "mac" if sys.platform == "darwin" else "windows" if sys.platform == "win32" else "other"


def updates_dir() -> Path | None:
    d = os.environ.get("CBL_STEMS_UPDATES")
    return Path(d) if d else None


def launcher_api() -> int:
    try:
        return int(os.environ.get("CBL_STEMS_LAUNCHER_API", "0"))
    except ValueError:
        return 0


def _get(url: str, limit: int) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": f"CBL-Stems/{__version__}"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise UpdateError("the download is larger than expected")
    return data


def _safe_members(z: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    total = 0
    for m in z.infolist():
        name = m.filename
        if name.startswith(("/", "\\")) or ".." in Path(name).parts or ":" in name:
            raise UpdateError(f"the update contains an unsafe path ({name})")
        total += m.file_size
    if total > MAX_UPDATE_BYTES * 3:
        raise UpdateError("the update unpacks to more than expected")
    return z.infolist()


class Updater:
    """The app's update state: shared by the background checks and the /api/update routes."""

    def __init__(self, fetch=_get, open_url=None) -> None:
        self.fetch = fetch          # (url, size limit) -> bytes: latest.json
        self.open_url = open_url or (lambda req: urllib.request.urlopen(req, timeout=TIMEOUT))
        self.lock = threading.Lock()
        self.checking = False
        self.checked_at: float | None = None
        self.error = ""
        self.offer: dict | None = None   # the signed manifest of a newer version
        self.download = {"state": "idle", "done": 0, "total": 0, "error": ""}
        self._thread: threading.Thread | None = None

    # --- can this copy update itself? ---
    def why_not(self) -> str:
        from . import paths

        if not paths.packaged():
            return "Running from the code folder: update with git pull."
        if public_key() is None:
            return "This copy has no release key, so it can't check for updates."
        if updates_dir() is None or launcher_api() < 1:
            return "This copy's launcher can't install updates: install the newest version by hand once."
        return ""

    def enabled(self) -> bool:
        return not self.why_not()

    # --- what's on disk ---
    def _ready_version(self) -> str | None:
        d = updates_dir()
        if not d or not self.offer:
            return None
        v = self.offer["version"]
        return v if (d / v / "ready.json").is_file() else None

    def failed(self) -> dict | None:
        d = updates_dir()
        try:
            f = json.loads((d / "failed.json").read_text(encoding="utf-8")) if d else None
        except (OSError, ValueError):
            return None
        if not isinstance(f, dict) or version_key(str(f.get("version", ""))) <= version_key(__version__):
            return None
        return {"version": str(f["version"]), "error": str(f.get("error", ""))[:500]}

    def just_updated(self) -> dict | None:
        """This version was installed as an update and its what's-new hasn't been read yet."""
        from . import settings

        d = updates_dir()
        if not d or settings.load().get("seen_version") == __version__:
            return None
        try:
            info = json.loads((d / __version__ / "ready.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return {"version": __version__, "notes": str(info.get("notes", ""))[:4000], "date": str(info.get("date", ""))}

    def mark_seen(self) -> None:
        from . import settings

        settings.save({"seen_version": __version__})

    def status(self) -> dict:
        with self.lock:
            offer = self.offer
            needs_installer = bool(offer) and int(offer.get("min_launcher", 1)) > launcher_api()
            installers = (offer or {}).get("installers") or {}
            download = dict(self.download)
            if offer and download["state"] in ("idle", "failed") and self._ready_version():
                download["state"] = "ready"
            return {
                "enabled": self.enabled(), "why_not": self.why_not(), "current": __version__,
                "checking": self.checking, "checked_at": self.checked_at, "error": self.error,
                "available": bool(offer), "latest": offer["version"] if offer else None,
                "notes": str(offer.get("notes", ""))[:4000] if offer else "",
                "date": str(offer.get("date", "")) if offer else "",
                "needs_installer": needs_installer,
                "installer_url": str(installers.get(platform_name(), RELEASES_PAGE)),
                "releases_page": RELEASES_PAGE, "download": download, "failed": self.failed(),
                "just_updated": self.just_updated() if self.enabled() else None,
            }

    # --- checking ---
    def check(self) -> dict:
        if not self.enabled():
            return self.status()
        with self.lock:
            busy = self.checking
            self.checking = True
        if busy:
            return self.status()
        try:
            raw = self.fetch(os.environ.get("CBL_STEMS_UPDATE_FEED") or FEED, 256_000)
            try:
                doc = json.loads(raw)
            except ValueError as e:
                raise UpdateError("the update information couldn't be read") from e
            signed = verify_manifest(doc, public_key())
            with self.lock:
                newer = version_key(signed["version"]) > version_key(__version__)
                if not (self.offer and newer and self.offer["version"] == signed["version"]):
                    self.offer = signed if newer else None
                    if self.download["state"] != "downloading":
                        self.download = {"state": "idle", "done": 0, "total": 0, "error": ""}
                self.error = ""
        except UpdateError as e:
            with self.lock:
                self.error = str(e)
        except Exception as e:  # offline, GitHub down, ...: try again later
            with self.lock:
                self.error = f"Couldn't check for updates ({type(e).__name__}: {e})"[:300]
        finally:
            with self.lock:
                self.checking = False
                self.checked_at = time.time()
        return self.status()

    def start_background_checks(self) -> None:
        if not self.enabled() or self._thread:
            return

        def loop():
            time.sleep(FIRST_CHECK_AFTER)
            while True:
                self.check()
                time.sleep(CHECK_EVERY)

        self._thread = threading.Thread(target=loop, name="update-checks", daemon=True)
        self._thread.start()

    # --- installing ---
    def install(self) -> dict:
        why = self.why_not()
        if why:
            raise UpdateError(why)
        with self.lock:
            offer = self.offer
            if not offer:
                raise UpdateError("There's no newer version to install.")
            if int(offer.get("min_launcher", 1)) > launcher_api():
                raise UpdateError("This update needs the new installer: download it from the releases page.")
            busy = self.download["state"] == "downloading"
            if not busy:
                self.download = {"state": "downloading", "done": 0, "total": int(offer["update"]["size"]), "error": ""}
        if busy:
            return self.status()
        threading.Thread(target=self._download, args=(offer,), name="update-download", daemon=True).start()
        return self.status()

    def _download(self, offer: dict) -> None:
        try:
            self.stage(offer)
            with self.lock:
                self.download["state"] = "ready"
        except Exception as e:
            msg = str(e) if isinstance(e, UpdateError) else f"{type(e).__name__}: {e}"
            with self.lock:
                self.download = {**self.download, "state": "failed", "error": msg[:300]}

    def _progress(self, done: int) -> None:
        with self.lock:
            self.download["done"] = done

    def stage(self, offer: dict) -> Path:
        """Download, check and unpack the update; ready.json is written last."""
        root = updates_dir()
        assert root is not None
        root.mkdir(parents=True, exist_ok=True)
        v = offer["version"]
        upd = offer["update"]
        part = root / f"{v}.zip.part"
        h = hashlib.sha256()
        done = 0
        req = urllib.request.Request(upd["url"], headers={"User-Agent": f"CBL-Stems/{__version__}"})
        with self.open_url(req) as r, open(part, "wb") as f:
            while True:
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                done += len(chunk)
                if done > min(int(upd["size"]), MAX_UPDATE_BYTES):
                    raise UpdateError("the download is larger than the update information says")
                h.update(chunk)
                f.write(chunk)
                self._progress(done)
        if done != int(upd["size"]) or h.hexdigest() != upd["sha256"]:
            part.unlink(missing_ok=True)
            raise UpdateError("the download doesn't match the signed checksum, so it was thrown away")

        tmp = root / f"{v}.tmp"
        final = root / v
        for d in (tmp, final):
            if d.exists():
                shutil.rmtree(d)
        try:
            with zipfile.ZipFile(part) as z:
                for m in _safe_members(z):
                    z.extract(m, tmp)
            build = json.loads((tmp / "build.json").read_text(encoding="utf-8"))
            if build.get("version") != v or not (tmp / "pyproject.toml").is_file() or not (tmp / "src").is_dir():
                raise UpdateError("the update's contents aren't what its information says")
            (tmp / "ready.json").write_text(json.dumps(offer, indent=2), encoding="utf-8")
            tmp.rename(final)
        except zipfile.BadZipFile as e:
            raise UpdateError("the update file is damaged") from e
        finally:
            part.unlink(missing_ok=True)
            if tmp.exists():
                shutil.rmtree(tmp, ignore_errors=True)
        return final

    def forget_failed(self) -> None:
        d = updates_dir()
        if d:
            (d / "failed.json").unlink(missing_ok=True)
