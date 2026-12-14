"""The web API, with a fake separation (no model needed)."""

import json

import pytest
from fastapi.testclient import TestClient

from cbl_stems import library
from cbl_stems.jobs import JobManager

from .conftest import write_wav


def fake_separation(job, progress, should_cancel, log):
    if job.kind == "analyse":
        (library.song_dir(job.slug) / "analysis.json").write_text(json.dumps({
            "tempo": {"bpm": 72.0, "steady": True, "time_signature": "4/4"}, "key": {"name": "G major"},
            "beats": [0.5, 1.33], "downbeats": [0.5]}))
        return ""
    log("Device: Test device")
    log("Chunk 10.0 s, overlap x2, batch 1")
    run_dir = library.song_dir(job.slug) / "stems" / "fake"
    run_dir.mkdir(parents=True, exist_ok=True)
    for i in range(10):
        if should_cancel():
            raise RuntimeError("Cancelled")
        progress((i + 1) / 10)
    src = library.source_file(library.song_dir(job.slug))
    for stem in job.stems or ["vocals", "bass"]:
        (run_dir / f"{stem}.flac").write_bytes(b"")  # content isn't read here
    (run_dir / "run.json").write_text(json.dumps({"model_id": "fake", "stems": job.stems, "src": src.name}))
    return "fake"


@pytest.fixture
def client(home):
    from cbl_stems.server import create_app

    from cbl_stems import registry

    for _, path in registry.load().get(None).files():  # the default model counts as downloaded
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"")
    jobs = JobManager(run_fn=fake_separation)
    with TestClient(create_app(jobs)) as c:
        c.jobs = jobs
        yield c


def test_import_separate_and_open(client, tmp_path):
    wav = write_wav(tmp_path / "Grace.wav")
    r = client.post("/api/songs", files={"file": ("Grace.wav", wav.read_bytes(), "audio/wav")})
    assert r.status_code == 200, r.text
    slug = r.json()["slug"]
    assert [s["slug"] for s in client.get("/api/songs").json()] == [slug]

    r = client.post("/api/jobs", json={"slugs": [slug], "stems": ["vocals", "drums"]})
    assert r.json()["added"] == [1]
    assert client.jobs.wait_idle()
    job, follow_up = client.get("/api/jobs").json()
    assert job["state"] == "done" and job["device_name"] == "Test device" and job["progress"] == 1.0
    assert follow_up["kind"] == "analyse" and follow_up["state"] == "done"   # analysed straight after

    song = client.get(f"/api/songs/{slug}").json()
    assert song["run"] == "fake"
    assert song["runs"][0]["stems"] == ["vocals", "drums"]
    assert song["project"]["run"] == "fake"
    assert song["analysis"] == {"bpm": 72.0, "steady": True, "time_signature": "4/4", "key": "G major"}
    assert song["analysis_full"]["beats"] == [0.5, 1.33]

    r = client.post("/api/jobs", json={"slugs": [slug], "kind": "analyse"})
    assert r.json()["added"] and client.jobs.wait_idle()
    assert client.post("/api/jobs", json={"slugs": [slug], "kind": "dance"}).status_code == 400


def test_rejects_wrong_file_type(client):
    r = client.post("/api/songs", files={"file": ("notes.txt", b"hello", "text/plain")})
    assert r.status_code == 400


def test_stem_audio_project_and_export(client, song):
    r = client.get(f"/api/songs/{song}/runs/test-model/bass.flac")
    assert r.status_code == 200 and r.content[:4] == b"fLaC"
    r = client.get(f"/api/songs/{song}/runs/test-model/bass.wav")
    assert r.status_code == 200 and r.content[:4] == b"RIFF"
    assert client.get(f"/api/songs/{song}/runs/test-model/nope.flac").status_code == 404
    assert client.get(f"/api/songs/{song}/runs/..%2F..%2Fx/bass.flac").status_code == 404

    mixer = {"master_db": 0, "stems": {"vocals": {"mute": True}}}
    r = client.put(f"/api/songs/{song}/project", json={"mixer": mixer})
    assert r.json()["mixer"] == mixer

    r = client.post(f"/api/songs/{song}/export", json={"run": "test-model", "kind": "mix", "mixer": mixer})
    assert r.status_code == 200, r.text
    name = r.json()["download"]
    assert name == "My Song - mix without vocals.wav"
    r = client.get(f"/api/songs/{song}/exports/{name}")
    assert r.status_code == 200 and r.content[:4] == b"RIFF"


def test_cancel_queued_job_and_remove_song(client, song):
    client.jobs._run_fn = lambda *a: __import__("time").sleep(0.5) or "fake"
    first = client.post("/api/jobs", json={"slugs": [song]}).json()["added"][0]
    assert client.post("/api/jobs", json={"slugs": [song]}).json()["added"] == []  # no duplicates
    assert client.delete(f"/api/songs/{song}").status_code == 409            # busy
    assert client.delete(f"/api/jobs/{first}").json()["cancelled"]
    assert client.jobs.wait_idle()
    assert client.delete(f"/api/songs/{song}").status_code == 200
    assert client.get("/api/songs").json() == []


def test_unknown_fields_are_refused(client, song):
    r = client.post("/api/jobs", json={"slugs": [song], "kidn": "analyse"})
    assert r.status_code == 422


def test_restart_needed_after_files_change(home, monkeypatch):
    from cbl_stems import server

    fingerprints = iter(["at start", "after git pull"])
    monkeypatch.setattr(server, "code_fingerprint", lambda: next(fingerprints))
    with TestClient(server.create_app(JobManager(run_fn=fake_separation))) as c:
        assert c.get("/api/info").json()["restart_needed"] is True
