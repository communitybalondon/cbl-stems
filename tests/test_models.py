"""The model manager: adding your own model, downloads, checks, delete, settings."""

import functools
import http.server
import threading
import time
from pathlib import Path

import pytest
import torch
from fastapi.testclient import TestClient

from cbl_stems import msst_bridge, paths, registry
from cbl_stems.jobs import JobManager

from .conftest import write_wav

ROFORMER_CFG = paths.MSST_DIR / "configs" / "config_musdb18_bs_roformer.yaml"


def tiny_roformer(folder: Path) -> tuple[Path, Path]:
    """A very small BS-RoFormer config + matching weights (random), like a real model's two files."""
    text = ROFORMER_CFG.read_text().replace("  dim: 192\n", "  dim: 16\n").replace("  depth: 6\n", "  depth: 1\n")
    cfg = folder / "my_tiny_bs_roformer.yaml"
    cfg.write_text(text)
    net, _ = _build(cfg)
    ckpt = folder / "my_tiny.ckpt"
    torch.save(net.state_dict(), ckpt)
    return cfg, ckpt


def _build(cfg: Path):
    msst_bridge._ensure_on_path()
    from utils.settings import get_model_from_config  # type: ignore

    return get_model_from_config("bs_roformer", str(cfg))


@pytest.fixture
def client(home):
    from cbl_stems.server import create_app

    jobs = JobManager(analyse_after_separation=False)  # the real work (adding, downloading)
    with TestClient(create_app(jobs)) as c:
        c.jobs = jobs
        yield c


def wait_job(client, job_id, timeout=120):
    end = time.time() + timeout
    while time.time() < end:
        job = next(j for j in client.get("/api/jobs").json() if j["id"] == job_id)
        if job["state"] not in ("queued", "running"):
            return job
        time.sleep(0.05)
    raise AssertionError("job didn't finish")


def test_guess_architecture_from_config_and_name():
    data = msst_bridge.read_config_yaml(ROFORMER_CFG)
    assert msst_bridge.guess_architecture(data, "BS-Rofo-SW-Fixed.yaml") == "bs_roformer"   # from the settings
    assert msst_bridge.guess_architecture({}, "config_vocals_mel_band_roformer.yaml") == "mel_band_roformer"
    assert msst_bridge.guess_architecture({"htdemucs": {}}, "x.yaml") == "htdemucs"
    assert msst_bridge.stems_in_config(data) == ["vocals"]
    ids = [a["id"] for a in msst_bridge.architectures()]
    assert ids[:3] == ["bs_roformer", "mel_band_roformer", "htdemucs"] and "scnet" in ids and len(ids) > 15


def test_add_your_own_model_from_files_then_check_default_and_delete(client, tmp_path):
    cfg, ckpt = tiny_roformer(tmp_path)
    r = client.post("/api/models/upload", files={"file": (cfg.name, cfg.read_bytes())})
    assert r.status_code == 200, r.text
    up = r.json()
    assert up["kind"] == "config" and up["architecture"] == "bs_roformer" and up["stems"] == ["vocals"]
    r = client.post(f"/api/models/upload?token={up['token']}", files={"file": (ckpt.name, ckpt.read_bytes())})
    assert r.json()["kind"] == "checkpoint"

    r = client.post("/api/models", json={
        "token": up["token"], "name": "My Tiny Vocals", "architecture": "bs_roformer",
        "config": {"file": cfg.name}, "checkpoint": {"file": ckpt.name}, "license": "test"})
    job = wait_job(client, r.json()["job"])
    assert job["state"] == "done", job["error"]
    assert job["model_id"] == "my-tiny-vocals"

    listed = {m["id"]: m for m in client.get("/api/models").json()["models"]}
    mine = listed["my-tiny-vocals"]
    assert mine["installed"] and mine["source"] == "local" and mine["stems"] == ["vocals"] and not mine["builtin"]
    assert not (paths.models_dir() / ".incoming" / up["token"]).exists()      # uploads tidied up
    entry = registry.load().get("my-tiny-vocals")
    assert entry.checkpoint.sha256 and entry.config.sha256                     # hashes recorded

    assert client.post("/api/models/my-tiny-vocals/verify").json()["ok"]
    with open(entry.checkpoint_path(), "ab") as f:                             # damage the file
        f.write(b"x")
    bad = client.post("/api/models/my-tiny-vocals/verify").json()
    assert not bad["ok"] and [f["ok"] for f in bad["files"]] == [True, False]

    r = client.put("/api/models/default", json={"model_id": "my-tiny-vocals"})
    assert r.json()["default"] == "my-tiny-vocals"
    r = client.delete("/api/models/my-tiny-vocals")
    assert r.json()["removed_from_list"] is True
    models = client.get("/api/models").json()
    assert "my-tiny-vocals" not in [m["id"] for m in models["models"]]
    assert models["default"] == "bs-roformer-sw"                               # back to the built-in default
    assert not entry.folder().exists()


def test_a_wrong_model_type_is_refused_and_nothing_is_kept(client, tmp_path):
    cfg, ckpt = tiny_roformer(tmp_path)
    up = client.post("/api/models/upload", files={"file": (cfg.name, cfg.read_bytes())}).json()
    client.post(f"/api/models/upload?token={up['token']}", files={"file": (ckpt.name, ckpt.read_bytes())})
    r = client.post("/api/models", json={
        "token": up["token"], "name": "Wrong", "architecture": "mel_band_roformer",
        "config": {"file": cfg.name}, "checkpoint": {"file": ckpt.name}})
    job = wait_job(client, r.json()["job"])
    assert job["state"] == "failed" and job["error"]
    assert "wrong" not in [m["id"] for m in client.get("/api/models").json()["models"]]
    assert not (paths.models_dir() / "wrong").exists()


def test_upload_refuses_other_files(client):
    r = client.post("/api/models/upload", files={"file": ("notes.txt", b"hello")})
    assert r.status_code == 400
    r = client.post("/api/models/upload", files={"file": ("x.yaml", b"audio: {}\n")})
    assert r.status_code == 400 and "stems" in r.json()["detail"]


@pytest.fixture
def web(tmp_path, monkeypatch):
    """A local web server for 'download' tests."""
    root = tmp_path / "www"
    root.mkdir()
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(root))
    handler.log_message = lambda *a: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    for var in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(var, "127.0.0.1,localhost")
    yield root, f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def test_add_model_from_links_and_download_again(client, tmp_path, web):
    root, base = web
    cfg, ckpt = tiny_roformer(root)
    r = client.post("/api/models/config-link", json={"url": f"{base}/{cfg.name}"})
    assert r.status_code == 200, r.text
    peek = r.json()
    assert peek["architecture"] == "bs_roformer" and peek["stems"] == ["vocals"]
    r = client.post("/api/models", json={
        "token": peek["token"], "name": "Linked", "architecture": peek["architecture"],
        "config": {"file": peek["file"], "url": peek["url"]}, "checkpoint": {"url": f"{base}/{ckpt.name}"}})
    job = wait_job(client, r.json()["job"])
    assert job["state"] == "done", job["error"]
    m = next(m for m in client.get("/api/models").json()["models"] if m["id"] == "linked")
    assert m["installed"] and m["can_download"]

    # Delete the files of a model with links: it can be downloaded again from the Models screen.
    entry = registry.load().get("linked")
    for _, p in entry.files():
        p.unlink()
    job = wait_job(client, client.post("/api/models/linked/download").json()["job"])
    assert job["state"] == "done", job["error"]
    assert registry.load().get("linked").is_installed()


def test_wrong_hash_start_fails_the_download(client, web):
    root, base = web
    (root / "w.th").write_bytes(b"not the real file")
    (root / "c.yaml").write_text(ROFORMER_CFG.read_text())
    registry.add_local(registry.ModelEntry(
        id="meta-like", name="Meta-like", architecture="htdemucs",
        checkpoint=registry.ModelFile(file="w.th", urls=[f"{base}/w.th"], sha256_prefix="deadbeef"),
        config=registry.ModelFile(file="c.yaml", urls=[f"{base}/c.yaml"]), source="local"))
    job = wait_job(client, client.post("/api/models/meta-like/download").json()["job"])
    assert job["state"] == "failed" and "Checksum mismatch" in job["error"]
    assert not registry.load().get("meta-like").checkpoint_path().exists()


def test_separating_with_a_model_not_downloaded_downloads_it_first(home, tmp_path):
    from cbl_stems.server import create_app

    order = []

    def fake(job, progress, should_cancel, log):
        order.append((job.kind, "start", time.time()))
        time.sleep(0.3 if job.kind == "download" else 0.01)
        order.append((job.kind, "end", time.time()))
        return job.model_id or ""

    jobs = JobManager(run_fn=fake, analyse_after_separation=False)
    with TestClient(create_app(jobs)) as c:
        wav = write_wav(tmp_path / "Song.wav")
        slug = c.post("/api/songs", files={"file": ("Song.wav", wav.read_bytes())}).json()["slug"]
        c.put("/api/settings", json={"device": "cpu"})
        r = c.post("/api/jobs", json={"slugs": [slug], "model_id": "htdemucs"})
        assert r.status_code == 200, r.text
        assert jobs.wait_idle()
        listed = c.get("/api/jobs").json()
        assert [j["kind"] for j in listed] == ["download", "separate"]
        sep = listed[1]
        assert sep["model_id"] == "htdemucs" and sep["device"] == "cpu"     # device from Settings
        download_end = next(t for k, e, t in order if k == "download" and e == "end")
        separate_start = next(t for k, e, t in order if k == "separate" and e == "start")
        assert separate_start >= download_end
        assert c.delete("/api/models/htdemucs").status_code == 200         # nothing using it now


def test_delete_refused_while_the_model_is_in_use(home):
    from cbl_stems.server import create_app

    release = threading.Event()

    def slow(job, progress, should_cancel, log):
        release.wait(5)
        return ""

    jobs = JobManager(run_fn=slow, analyse_after_separation=False)
    with TestClient(create_app(jobs)) as c:
        c.post("/api/models/htdemucs/download")
        assert c.delete("/api/models/htdemucs").status_code == 409
        release.set()
        assert jobs.wait_idle()


def test_settings(home):
    from cbl_stems.server import create_app

    with TestClient(create_app(JobManager(run_fn=lambda *a: ""))) as c:
        assert c.get("/api/settings").json()["device"] == "auto"
        assert c.put("/api/settings", json={"device": "gpu?"}).status_code == 400
        assert c.put("/api/settings", json={"device": "cpu"}).json()["device"] == "cpu"
        assert c.get("/api/settings").json()["device"] == "cpu"
        # player pitch options: both on unless turned off
        got = c.get("/api/settings").json()
        assert got["keep_tone"] is True and got["drums_keep_pitch"] is True
        assert c.put("/api/settings", json={"drums_keep_pitch": False}).json()["drums_keep_pitch"] is False
        assert c.get("/api/settings").json()["keep_tone"] is True
