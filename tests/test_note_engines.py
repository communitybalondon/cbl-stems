"""Note engines side by side (M7): storage, choice per stem, endpoints, jobs; the copied
networks run (random weights, so no downloads)."""

import json

import numpy as np
import pytest
import torch
from fastapi.testclient import TestClient

from cbl_stems import library, note_engines, notes
from cbl_stems.jobs import JobManager


def test_which_engines_do_which_stems():
    assert note_engines.for_stem("piano") == ["basic_pitch", "transkun", "muscriptor-small", "muscriptor-medium"]
    assert "transkun" not in note_engines.for_stem("bass")
    assert note_engines.ready("basic_pitch")


def _fake_find(engine, stem, audio_file, device, log=print, progress=None, should_cancel=None):
    pitch = {"transkun": 60, "muscriptor-small": 62}[engine]
    return [[0.5, 1.0, pitch, 0.8], [0.6, 0.9, pitch + 4, 0.8]], {"method": engine}


@pytest.fixture
def fake_engines(monkeypatch):
    monkeypatch.setattr(note_engines, "find", _fake_find)
    monkeypatch.setattr(notes, "detect", lambda audio, stem, progress=None: [[0.5, 1.0, 48, 0.7]])


def test_engines_side_by_side_and_the_choice(song, fake_engines):
    notes.transcribe(song, ["bass"])                                    # Basic Pitch, as before
    assert (library.song_dir(song) / "notes" / "bass.json").is_file()
    with pytest.raises(RuntimeError, match="doesn't do bass"):
        notes.transcribe(song, ["bass"], engine="transkun")
    notes.transcribe(song, ["bass"], engine="muscriptor-small")
    assert (library.song_dir(song) / "notes" / "muscriptor-small" / "bass.json").is_file()
    assert notes.found_engines(song) == {"bass": ["basic_pitch", "muscriptor-small"]}
    assert notes.read(song, "bass")["engine"] == "basic_pitch"         # nothing chosen yet
    # one note at a time on bass, as for Basic Pitch: no two notes overlap
    ms = notes.read(song, "bass", "muscriptor-small")["notes"]
    assert ms and all(a[1] <= b[0] for a, b in zip(ms, ms[1:]))
    notes.choose(song, "bass", "muscriptor-small")
    assert notes.read(song, "bass")["engine"] == "muscriptor-small"
    notes.choose(song, "vocals", "transkun")                            # chosen but never run:
    assert notes.read(song, "vocals") is None                           # (no Basic Pitch either)
    with pytest.raises(ValueError):
        notes.choose(song, "bass", "nope")
    assert notes.available(song) == ["bass"]


def test_each_stem_uses_its_default_engine_and_falls_back(song, fake_engines, monkeypatch):
    monkeypatch.setattr(note_engines, "STEM_DEFAULTS", {"bass": "muscriptor-small", "vocals": "muscriptor-small"})
    assert sorted(notes.transcribe(song)) == ["bass", "other", "vocals"]          # auto
    assert notes.found_engines(song) == {"bass": ["muscriptor-small"], "other": ["basic_pitch"],
                                         "vocals": ["muscriptor-small"]}
    assert notes.read(song, "bass")["engine"] == "muscriptor-small"            # shown: the default
    notes.transcribe(song, ["bass"], engine="basic_pitch")
    assert notes.read(song, "bass")["engine"] == "muscriptor-small"            # the default still wins...
    notes.choose(song, "bass", "basic_pitch")
    assert notes.read(song, "bass")["engine"] == "basic_pitch"                 # ...until one is chosen

    calls = []

    def no_access(engine, stem, *a, **k):
        calls.append(stem)
        raise RuntimeError("MuScriptor's licence needs accepting on Hugging Face")

    monkeypatch.setattr(note_engines, "find", no_access)
    logged = []
    assert notes.transcribe(song, ["vocals", "bass"], log=logged.append) == ["vocals", "bass"]
    assert calls == ["vocals"]                                                  # tried once, not per stem
    assert any("Using Basic Pitch instead" in line for line in logged)
    assert notes.read(song, "vocals", "basic_pitch") and notes.read(song, "bass", "basic_pitch")
    with pytest.raises(RuntimeError, match="licence"):                          # asked for by name: no fallback
        notes.transcribe(song, ["vocals"], engine="muscriptor-small")


def test_the_owners_defaults():
    import importlib

    fresh = importlib.reload(note_engines)  # the module as shipped, not the tests' Basic Pitch-only patch
    try:
        assert {s: fresh.default_for(s) for s in ("piano", "guitar", "bass", "vocals", "other")} == {
            "piano": "muscriptor-medium", "guitar": "muscriptor-medium", "bass": "muscriptor-medium",
            "vocals": "muscriptor-medium", "other": "basic_pitch"}
    finally:
        importlib.reload(note_engines)


def test_endpoints_and_job(song, fake_engines):
    from cbl_stems.server import create_app

    with TestClient(create_app(JobManager())) as c:
        r = c.post("/api/jobs", json={"slugs": [song], "kind": "notes", "stems": ["bass"], "engine": "muscriptor-small"})
        assert r.status_code == 200, r.text
        assert c.post("/api/jobs", json={"slugs": [song], "kind": "notes", "engine": "nope"}).status_code == 400
        import time
        for _ in range(100):
            states = [j["state"] for j in c.get("/api/jobs").json()]
            if states and all(s in ("done", "failed") for s in states):
                break
            time.sleep(0.05)
        info = c.get(f"/api/songs/{song}/notes").json()
        assert info["engines"] == {"bass": ["muscriptor-small"]}
        assert {e["id"] for e in info["catalogue"]} == set(note_engines.ENGINES)
        assert c.get(f"/api/songs/{song}/notes/bass?engine=muscriptor-small").json()["engine"] == "muscriptor-small"
        assert c.get(f"/api/songs/{song}/notes/bass?engine=transkun").status_code == 404
        assert c.put(f"/api/songs/{song}/notes/bass/engine", json={"engine": "muscriptor-small"}).json()["chosen"] == {
            "bass": "muscriptor-small"}
        assert c.put(f"/api/songs/{song}/notes/bass/engine", json={"engine": "x"}).status_code == 400
        assert c.get(f"/api/songs/{song}/notes/bass").json()["engine"] == "muscriptor-small"
        assert c.get(f"/api/songs/{song}/notes/bass.mid").status_code == 200


def test_stuck_muscriptor_stretches_are_left_out():
    found = [[1.0, 1.5, 40, 0.8], [6.0, 6.2, 41, 0.8], [9.9, 10.1, 42, 0.8], [10.0, 10.5, 43, 0.8]]
    assert note_engines.drop_stuck(found, [5.0]) == [[1.0, 1.5, 40, 0.8], [10.0, 10.5, 43, 0.8]]
    msg = "chunk 38 (seek=190.0s) did not emit EOS within 2000 tokens"
    assert float(note_engines._EOS.search(msg).group(2)) == 190.0


def test_transkun_mel_filters_match_the_htk_formula():
    import librosa

    from cbl_stems.note_models.transkun.Util import melscale_fbanks

    ours = melscale_fbanks(n_freqs=2049, f_min=30, f_max=8000, n_mels=229, sample_rate=44100).numpy()
    theirs = librosa.filters.mel(sr=44100, n_fft=4096, n_mels=229, fmin=30, fmax=8000, htk=True, norm=None).T
    assert ours.shape == theirs.shape and np.abs(ours - theirs).max() < 1e-3


def test_transkun_network_runs():
    from cbl_stems.note_models.transkun.ModelTransformer import TransKun

    conf = TransKun.Config()
    conf.__dict__.update(json.load(open(note_engines.Path(note_engines.__file__).parent / "note_models" / "transkun"
                                        / "2.0.conf"))["Model"]["config"])
    model = TransKun(conf=conf).eval()
    with torch.no_grad():
        found = model.transcribe(torch.rand(44100 * 2, 2) * 0.01, discardSecondHalf=False)
    assert isinstance(found, list)


def test_muscriptor_vocabulary_has_our_stems():
    from cbl_stems.note_models.muscriptor.tokenizer.mt3 import MT3_FULL_PLUS_GROUP_NAMES

    for names in note_engines.MUSCRIPTOR_INSTRUMENTS.values():
        assert names is None or all(n in MT3_FULL_PLUS_GROUP_NAMES for n in names)


def test_muscriptor_from_a_shared_file(home, monkeypatch, tmp_path):
    """Models > Note engines > Add from a file: told apart by checksum, checked, then used."""
    import hashlib
    import io

    from cbl_stems.server import create_app

    monkeypatch.setenv("CBL_STEMS_MODELS", str(tmp_path / "models"))
    data = b"pretend weights" * 1000
    monkeypatch.setitem(note_engines.MUSCRIPTOR_FILES, "small", {
        **note_engines.MUSCRIPTOR_FILES["small"], "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)})
    c = TestClient(create_app(JobManager(run_fn=lambda *a: "")))
    info = c.get("/api/note-engines").json()
    assert [e["id"] for e in info["engines"]] == ["muscriptor-small", "muscriptor-medium"] and info["conditions"]
    up = {"file": ("model.safetensors", io.BytesIO(data))}
    assert c.post("/api/note-engines/file", files=up).status_code == 400          # conditions not accepted
    bad = c.post("/api/note-engines/file?accepted=true", files={"file": ("x.safetensors", io.BytesIO(b"nope"))})
    assert bad.status_code == 400 and "isn't MuScriptor" in bad.json()["detail"]
    r = c.post("/api/note-engines/file?accepted=true", files={"file": ("model.safetensors", io.BytesIO(data))})
    assert r.status_code == 200 and r.json()["added"] == "muscriptor-small"
    small = next(e for e in r.json()["engines"] if e["id"] == "muscriptor-small")
    assert small["ready"] and small["from_file"]
    folder = tmp_path / "models" / "notes" / "muscriptor-small"
    assert json.loads((folder / "config.json").read_text())["variant"] == "small"
    assert note_engines._muscriptor_weights("small", print) == folder / "model.safetensors"   # no download
    assert not list((tmp_path / "models" / "notes").glob(".*part"))


def test_a_bad_token_is_refused():
    with pytest.raises(ValueError, match="hf_"):
        note_engines.save_hf_token("not-a-token")
