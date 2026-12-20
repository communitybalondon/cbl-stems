"""Self-updates: signatures, the app's check/download, the launcher's install and fallback,
and the release tools."""

import hashlib
import io
import json
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cbl_stems import __version__, ed25519, updates
from cbl_stems.jobs import JobManager

from .test_packaging import ROOT, load

SECRET = bytes(range(32))
PUBLIC = ed25519.public_key(SECRET)


def test_ed25519_matches_rfc8032():
    sk = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
    pk = ed25519.public_key(sk)
    assert pk.hex() == "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"
    sig = ed25519.sign(sk, b"")
    assert sig.hex().startswith("e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e0652249015")
    assert ed25519.verify(pk, b"", sig)
    assert not ed25519.verify(pk, b"x", sig)
    assert not ed25519.verify(pk, b"", sig[:-1] + bytes([sig[-1] ^ 1]))
    sk2 = bytes.fromhex("4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb")
    assert ed25519.sign(sk2, b"\x72").hex().startswith("92a009a9f0d4cab8720e820b5f642540a2b27b54")


def next_version() -> str:
    parts = [int(x) for x in __version__.split(".")]
    parts[-1] += 1
    return ".".join(map(str, parts))


def update_zip(version: str, extra: dict | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("build.json", json.dumps({"version": version, "build_id": f"{version}-test"}))
        z.writestr("pyproject.toml", f'[project]\nname = "cbl-stems"\nversion = "{version}"\n')
        z.writestr("src/cbl_stems/__init__.py", f'__version__ = "{version}"\n')
        for name, data in (extra or {}).items():
            z.writestr(name, data)
    return buf.getvalue()


def signed(version: str, data: bytes, secret: bytes = SECRET, **over) -> dict:
    s = {"app": "cbl-stems", "version": version, "date": "2026-12-20", "notes": "- New things\n- More",
         "min_launcher": 1,
         "update": {"url": "https://example.org/u.zip", "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)},
         "installers": {"mac": "https://example.org/mac.zip", "windows": "https://example.org/win.exe"}, **over}
    return {"signed": s, "signature": ed25519.sign(secret, updates.canonical(s)).hex()}


def test_manifest_signature_is_checked():
    data = update_zip("9.9.9")
    doc = signed("9.9.9", data)
    assert updates.verify_manifest(doc, PUBLIC)["version"] == "9.9.9"
    tampered = json.loads(json.dumps(doc))
    tampered["signed"]["update"]["url"] = "https://evil.example/u.zip"
    with pytest.raises(updates.UpdateError, match="signed"):
        updates.verify_manifest(tampered, PUBLIC)
    with pytest.raises(updates.UpdateError, match="signed"):
        updates.verify_manifest(signed("9.9.9", data, secret=bytes(32)), PUBLIC)  # someone else's key
    with pytest.raises(updates.UpdateError):
        updates.verify_manifest(signed("9.9.9", data, update={"url": "http://x/u.zip"}), PUBLIC)
    with pytest.raises(updates.UpdateError):
        updates.verify_manifest({"nope": 1}, PUBLIC)


@pytest.fixture
def packaged(monkeypatch, tmp_path):
    key = tmp_path / "update_key.txt"
    key.write_text(PUBLIC.hex())
    monkeypatch.setattr(updates, "KEY_FILE", key)
    monkeypatch.setenv("CBL_STEMS_PACKAGED", "1")
    monkeypatch.setenv("CBL_STEMS_UPDATES", str(tmp_path / "updates"))
    monkeypatch.setenv("CBL_STEMS_LAUNCHER_API", "1")
    return tmp_path / "updates"


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def updater_for(doc: dict, data: bytes) -> updates.Updater:
    return updates.Updater(fetch=lambda url, limit: json.dumps(doc).encode(),
                           open_url=lambda req: FakeResponse(data))


def test_not_offered_outside_the_app(home, monkeypatch):
    u = updates.Updater(fetch=lambda *a: pytest.fail("shouldn't check"))
    assert not u.enabled() and "git pull" in u.why_not()
    assert u.check()["available"] is False
    with pytest.raises(updates.UpdateError):
        u.install()


def test_check_download_and_stage(home, packaged):
    v = next_version()
    data = update_zip(v)
    u = updater_for(signed(v, data), data)
    s = u.check()
    assert s["enabled"] and s["available"] and s["latest"] == v and not s["needs_installer"] and not s["error"]
    assert s["download"]["state"] == "idle"
    folder = u.stage(u.offer)
    assert (folder / "ready.json").is_file() and json.loads((folder / "build.json").read_text())["version"] == v
    assert not list(packaged.glob("*.part")) and not list(packaged.glob("*.tmp"))
    assert u.status()["download"]["state"] == "ready"


def test_an_older_or_same_version_isnt_offered(home, packaged):
    data = update_zip(__version__)
    assert not updater_for(signed(__version__, data), data).check()["available"]
    assert not updater_for(signed("0.0.1", update_zip("0.0.1")), data).check()["available"]


def test_a_bad_signature_or_download_is_refused(home, packaged):
    v = next_version()
    data = update_zip(v)
    bad = updater_for(signed(v, data, secret=bytes(32)), data).check()
    assert not bad["available"] and "release key" in bad["error"]

    u = updater_for(signed(v, data), data + b"x")   # the download isn't what was signed
    u.check()
    with pytest.raises(updates.UpdateError):
        u.stage(u.offer)
    assert not (packaged / v).exists()

    evil = update_zip(v, {"../outside.txt": "x"})
    u = updater_for(signed(v, evil), evil)
    u.check()
    with pytest.raises(updates.UpdateError, match="unsafe"):
        u.stage(u.offer)
    assert not (packaged.parent / "outside.txt").exists()

    wrong = update_zip("7.7.7")  # says it's v but contains another version
    u = updater_for(signed(v, wrong), wrong)
    u.check()
    with pytest.raises(updates.UpdateError):
        u.stage(u.offer)


def test_an_update_needing_a_new_launcher_points_at_the_installer(home, packaged, monkeypatch):
    monkeypatch.setattr(updates, "platform_name", lambda: "mac")
    v = next_version()
    data = update_zip(v)
    u = updater_for(signed(v, data, min_launcher=2), data)
    s = u.check()
    assert s["available"] and s["needs_installer"] and s["installer_url"].startswith("https://example.org/")
    with pytest.raises(updates.UpdateError, match="installer"):
        u.install()


def test_offline_is_just_an_error_to_retry(home, packaged):
    def offline(*a):
        raise OSError("no internet")

    s = updates.Updater(fetch=offline).check()
    assert not s["available"] and "no internet" in s["error"] and s["checked_at"]


def test_update_routes(home, packaged):
    from cbl_stems.server import create_app

    v = next_version()
    data = update_zip(v)
    app = create_app(JobManager(run_fn=lambda *a: ""))
    app.state.updater = updater_for(signed(v, data), data)
    with TestClient(app) as c:
        assert c.get("/api/update").json()["available"] is False      # not checked yet
        assert c.post("/api/update/check").json()["latest"] == v
        assert c.post("/api/update/install").status_code == 200
        for _ in range(100):
            if c.get("/api/update").json()["download"]["state"] != "downloading":
                break
            import time

            time.sleep(0.02)
        assert c.get("/api/update").json()["download"]["state"] == "ready"
        packaged.joinpath("failed.json").write_text(json.dumps({"version": v, "error": "boom"}))
        assert c.get("/api/update").json()["failed"] == {"version": v, "error": "boom"}
        assert c.post("/api/update/forget-failed").json()["failed"] is None


def test_after_an_update_whats_new_shows_once(home, packaged, monkeypatch):
    from cbl_stems import settings

    monkeypatch.setenv("CBL_STEMS_SETTINGS", str(packaged.parent / "settings.json"))
    u = updates.Updater(fetch=lambda *a: b"{}")
    assert u.status()["just_updated"] is None                       # installed by hand: nothing to say
    (packaged / __version__).mkdir(parents=True)
    (packaged / __version__ / "ready.json").write_text(json.dumps({"version": __version__, "notes": "- Shiny"}))
    assert u.status()["just_updated"]["notes"] == "- Shiny"
    u.mark_seen()
    assert settings.load()["seen_version"] == __version__ and u.status()["just_updated"] is None


# --- the launcher ------------------------------------------------------------------------------
@pytest.fixture
def launcher(monkeypatch, tmp_path):
    monkeypatch.setenv("CBL_STEMS_SUPPORT", str(tmp_path / "support"))
    mod = load("cbl_launcher_updates", "packaging/launcher.py")
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "build.json").write_text(json.dumps({"version": "1.0.0", "build_id": "1.0.0-a"}))
    monkeypatch.setattr(mod, "HERE", bundle)
    monkeypatch.setattr(mod, "BUILD", {"version": "1.0.0", "build_id": "1.0.0-a"})
    monkeypatch.setattr(mod, "torch_flavour", lambda: "default")

    def fake_setup(status, source=None, build=None):  # copy only: no uv
        import shutil

        source, build = source or mod.HERE, build or mod.BUILD
        if (source / "broken").exists():
            raise RuntimeError("uv sync failed")
        mod.STAMP.unlink(missing_ok=True)
        shutil.rmtree(mod.CODE, ignore_errors=True)
        shutil.copytree(source, mod.CODE)
        mod.env_python().parent.mkdir(parents=True, exist_ok=True)
        mod.env_python().write_text("")
        mod.STAMP.write_text(mod.wanted_stamp(build))

    monkeypatch.setattr(mod, "setup", fake_setup)
    return mod


def downloaded(mod, version: str, broken: bool = False, min_launcher: int = 1) -> Path:
    d = mod.UPDATES / version
    d.mkdir(parents=True)
    (d / "build.json").write_text(json.dumps({"version": version, "build_id": f"{version}-b"}))
    if broken:
        (d / "broken").write_text("")
    (d / "ready.json").write_text(json.dumps({"version": version, "min_launcher": min_launcher}))
    return d


def test_launcher_installs_the_newest_and_keeps_it(launcher):
    mod = launcher
    status = mod.Status()
    assert mod.needs_setup()
    mod.install(status)
    assert mod.read_build(mod.CODE)["version"] == "1.0.0" and not mod.needs_setup()

    downloaded(mod, "1.0.1")
    (mod.UPDATES / "1.0.2.tmp").mkdir()               # an interrupted unpack: ignored, then tidied
    downloaded(mod, "1.0.3", min_launcher=2)          # needs a newer launcher: never installed here
    assert mod.pick_code()[1]["version"] == "1.0.1" and mod.needs_setup()
    mod.install(status)
    assert mod.CURRENT["version"] == "1.0.1" and status.version == "1.0.1"
    assert mod.read_build(mod.CODE)["version"] == "1.0.1" and not mod.needs_setup()
    assert not (mod.UPDATES / "1.0.2.tmp").exists() and (mod.UPDATES / "1.0.1").exists()

    # Reinstalling the (older) app by hand doesn't undo the update.
    assert mod.pick_code()[0] == mod.CODE
    # A new build of the same version from the installer does get installed.
    mod.BUILD = {"version": "1.0.1", "build_id": "1.0.1-rebuilt"}
    (mod.HERE / "build.json").write_text(json.dumps(mod.BUILD))
    mod.UPDATES.joinpath("1.0.1").rename(mod.UPDATES / "gone")
    assert mod.needs_setup()


def test_a_failed_update_goes_back_and_is_reported(launcher):
    mod = launcher
    status = mod.Status()
    mod.install(status)
    downloaded(mod, "1.1.0", broken=True)
    assert mod.needs_setup()
    mod.install(status)
    assert mod.read_build(mod.CODE)["version"] == "1.0.0" and mod.CURRENT["version"] == "1.0.0"
    failed = json.loads(mod.FAILED.read_text())
    assert failed["version"] == "1.1.0" and "uv sync failed" in failed["error"]
    assert not mod.needs_setup()                       # not tried again at every start
    mod.FAILED.unlink()                               # the app's Try again
    assert mod.needs_setup()


def test_engine_hears_where_updates_go(launcher):
    env = launcher.engine_env()
    assert env["CBL_STEMS_UPDATES"] == str(launcher.UPDATES) and env["CBL_STEMS_LAUNCHER_API"] == "1"


# --- the release tools ---------------------------------------------------------------------------
def test_build_makes_the_update_package_and_notes(monkeypatch, tmp_path):
    build = load("cbl_build_updates", "packaging/build.py")
    assert "updates itself" in build.release_notes("0.9.1") and "what's new" in build.release_notes("0.9.2")
    with pytest.raises(SystemExit, match="no section"):
        build.release_notes("99.0.0")
    monkeypatch.setattr(build, "BUILD", tmp_path / "build")
    monkeypatch.setattr(build, "DIST", tmp_path / "dist")
    monkeypatch.setattr(build, "git", lambda *a: "")
    out = build.build_update("0.9.1", "0.9.1-test")
    with zipfile.ZipFile(out) as z:
        names = set(z.namelist())
        assert json.loads(z.read("build.json")) == {"version": "0.9.1", "build_id": "0.9.1-test"}
    assert {"pyproject.toml", "uv.lock", "src/cbl_stems/updates.py", "launcher.py"} <= names
    assert not any("__pycache__" in n or n.endswith(".pt") for n in names)


def test_release_signs_what_the_app_accepts(monkeypatch, tmp_path):
    monkeypatch.setenv("CBL_STEMS_RELEASE_KEY", str(tmp_path / "key"))
    release = load("cbl_release", "packaging/release.py")
    monkeypatch.setattr(release, "PUBLIC_KEY_FILE", tmp_path / "update_key.txt")
    assert release.keygen() == 0
    assert (tmp_path / "key").stat().st_mode & 0o077 == 0     # only the owner can read it
    with pytest.raises(SystemExit, match="already"):
        release.keygen()
    secret = release.secret_key()
    public = bytes.fromhex((tmp_path / "update_key.txt").read_text().strip())
    assert ed25519.public_key(secret) == public
    upd = tmp_path / "CBL-Stems-1.2.3-update.zip"
    upd.write_bytes(update_zip("1.2.3"))
    doc = release.manifest("1.2.3", upd, "- notes\n", secret)
    s = updates.verify_manifest(doc, public)
    assert s["update"]["url"].endswith("/releases/download/v1.2.3/CBL-Stems-1.2.3-update.zip")
    assert s["update"]["sha256"] == hashlib.sha256(upd.read_bytes()).hexdigest()
    assert s["min_launcher"] == 1 and s["notes"] == "- notes"


def test_the_app_ships_a_release_key_once_made():
    key = ROOT / "src" / "cbl_stems" / "update_key.txt"
    if key.exists():
        assert len(bytes.fromhex(key.read_text().strip())) == 32
