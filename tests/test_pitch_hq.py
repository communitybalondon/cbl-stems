"""High-quality key change (Rubber Band R3 renders) and the pitch options in exports."""

import numpy as np
import pytest
from fastapi.testclient import TestClient

from cbl_stems import export, pitch_hq
from cbl_stems.jobs import JobManager

SR = 44100


def _peak_hz(x, sr=SR):
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    return np.argmax(spec) * sr / len(x)


def test_shift_moves_the_pitch_and_keeps_the_length():
    t = np.arange(SR * 2) / SR
    tone = np.sin(2 * np.pi * 440 * t).astype(np.float32)
    y = pitch_hq.shift(np.stack([tone, tone]), SR, -12, formant=False)
    assert y.shape == (2, SR * 2)
    assert abs(_peak_hz(y[0, SR // 2: SR + SR // 2]) - 220) < 5


def test_tags():
    assert pitch_hq.tag(-3, True) == "m3f" and pitch_hq.tag(2, False) == "p2"


def test_render_status_and_tidy(song):
    assert not pitch_hq.status(song, "test-model", -2, True, ["drums"])["ready"]
    folder = pitch_hq.render(song, "test-model", -2, True, ["drums"], log=lambda m: None)
    st = pitch_hq.status(song, "test-model", -2, True, ["drums"])
    assert st["ready"] and "drums" not in st["stems"] and (folder / "bass.flac").is_file()
    for semis in (-1, 1, 3):   # only the newest few renders are kept
        pitch_hq.render(song, "test-model", semis, False, ["drums", "vocals", "other"], log=lambda m: None)
    assert len([p for p in folder.parent.iterdir() if p.is_dir()]) == pitch_hq.KEEP_RENDERS


def test_endpoint_queues_one_render_and_drops_old_keys(song):
    from cbl_stems.server import create_app

    import threading

    gate = threading.Event()   # the stand-in render "takes a while", like a real one

    def slow(job, progress, should_cancel, log):
        while not gate.is_set() and not should_cancel():
            gate.wait(0.05)
        if should_cancel():
            raise pitch_hq.Cancelled()
        return ""

    jobs = JobManager(run_fn=slow)
    with TestClient(create_app(jobs)) as c:
        url = f"/api/songs/{song}/runs/test-model/pitched"
        assert c.post(url, json={"semitones": 0}).status_code == 400
        first = c.post(url, json={"semitones": -3, "formant": True, "skip": ["drums"]}).json()
        assert first["ready"] is False
        again = c.post(url, json={"semitones": -3, "formant": True, "skip": ["drums"]}).json()
        assert again["job"] == first["job"]                  # not queued twice
        other = c.post(url, json={"semitones": -5, "formant": True, "skip": ["drums"]}).json()
        states = {j["id"]: j["state"] for j in c.get("/api/jobs").json()}
        assert other["job"] != first["job"] and states[first["job"]] in ("cancelled", "running")
        gate.set()
        pitch_hq.render(song, "test-model", -4, True, ["drums"], log=lambda m: None)
        ready = c.post(url, json={"semitones": -4, "formant": True, "skip": ["drums"]}).json()
        assert ready["ready"] and ready["job"] is None
        r = c.get(f"/api/songs/{song}/runs/test-model/pitched/{ready['tag']}/bass.flac")
        assert r.status_code == 200 and r.headers["content-type"] == "audio/flac"
        assert c.get(f"/api/songs/{song}/runs/test-model/pitched/{ready['tag']}/drums.flac").status_code == 404
        assert c.get(f"/api/songs/{song}/runs/test-model/pitched/..%2F/bass.flac").status_code == 404


@pytest.mark.parametrize("hq", [False, True])
def test_export_retune_leaves_the_drums_and_keeps_stems_aligned(hq):
    t = np.arange(SR) / SR
    tone = np.stack([np.sin(2 * np.pi * 440 * t)] * 2).astype(np.float32)
    tracks = {"piano": tone.copy(), "drums": tone.copy()}
    out = export.retune_tracks(tracks, SR, -12, 1.0, keep_tone=True, drums_keep_pitch=True, hq=hq)
    assert out["piano"].shape == out["drums"].shape
    assert np.allclose(out["drums"], tone[:, : out["drums"].shape[1]], atol=1e-6)   # untouched at 100%
    assert abs(_peak_hz(out["piano"][0, SR // 4: 3 * SR // 4]) - 220) < 6
    slow = export.retune_tracks(tracks, SR, -12, 0.8, drums_keep_pitch=True, hq=hq)
    assert slow["piano"].shape == slow["drums"].shape and abs(slow["drums"].shape[1] - SR / 0.8) < SR * 0.02
    assert abs(_peak_hz(slow["drums"][0, SR // 4: SR]) - 440) < 6                   # slower, same pitch
