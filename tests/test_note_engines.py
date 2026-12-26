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
    assert note_engines.for_stem("piano") == [
        "basic_pitch", "transkun", "bytedance", "aria-amt", "muscriptor-small", "muscriptor-medium", "muscriptor-large"]
    assert note_engines.for_stem("bass") == ["basic_pitch", "muscriptor-small", "muscriptor-medium", "muscriptor-large"]
    assert note_engines.for_stem("keys-electric-piano") == note_engines.for_stem("piano")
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
    assert [e["id"] for e in info["engines"]] == ["muscriptor-small", "muscriptor-medium", "muscriptor-large"] and info["conditions"]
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


# --- ByteDance, Aria-AMT and MuScriptor large (0.11.1) ---
def test_bytedance_peaks_and_notes():
    from cbl_stems.note_models.bytedance import transcribe as bd

    rng = np.random.default_rng(0)
    x = np.convolve(rng.random(4000), np.hanning(9) / 4, "same").reshape(-1, 40)[:, :8].astype(np.float32)
    peak, shift = bd.peaks(x, 0.3, 2)

    def original(k, n):       # the loop in piano_transcription_inference
        v = x[:, k]
        ok = v[n] > 0.3 and all(v[n - i] >= v[n - i - 1] and v[n + i] >= v[n + i + 1] for i in range(2))
        return ok

    assert all(peak[n, k] == original(k, n) for k in range(8) for n in range(2, len(x) - 2))
    assert not peak[:2].any() and not peak[-2:].any() and np.abs(shift).max() <= 0.5

    def bump(at, frames=600, key=39):
        y = np.zeros((frames, 88), np.float32)
        for a in at:
            for i, h in ((-2, 0.2), (-1, 0.6), (0, 0.9), (1, 0.6), (2, 0.2)):
                y[a + i, key] = h
        return y

    frame = np.zeros((600, 88), np.float32)
    frame[100:180, 39] = frame[300:560, 39] = 1.0
    velocity = np.full((600, 88), 0.5, np.float32)
    notes = bd.notes_from(bump([100, 300, 400]), bump([178]), frame, velocity)
    assert [(round(a, 2), round(b, 2), p, v) for a, b, p, v in notes] == [
        (1.0, 1.78, 60, 0.5), (3.0, 3.99, 60, 0.5), (4.0, 5.6, 60, 0.5)]    # the second is struck again


def test_bytedance_network_runs_on_any_length():
    from cbl_stems.note_models.bytedance import transcribe as bd
    from cbl_stems.note_models.bytedance.model import NoteModel

    torch.manual_seed(0)
    model = NoteModel().eval()
    model.logmel_extractor.melW.data.fill_(0.01)
    seen = []
    out = bd.outputs(model, np.random.default_rng(0).standard_normal(16000 * 12).astype(np.float32) * 0.1, "cpu", seen.append)
    assert [o.shape for o in out] == [(2000, 88)] * 4 and seen[-1] == 1.0       # 12 s, padded to 20


def _aria_tokens(notes, start, prompt_until=10000, until=20000):
    """What a perfect Aria-AMT would write for the 30 s from `start`: (tokens, prompt)."""
    held = [("prev", p) for a, b, p, v in notes if a < start < b]
    events = []
    for a, b, p, v in notes:
        if b > start and a < start + until:
            if a >= start:
                events.append((a - start, 2, p, v))
            if b < start + until:
                events.append((b - start, 1, p, v))
    out = [*held, "<S>"]
    for t, kind, p, v in sorted(events):
        out += [("on", p), ("onset", t), ("vel", v)] if kind == 2 else [("off", p), ("onset", t)]
    return out


def test_aria_steps_join_up_to_the_whole_song():
    from cbl_stems.note_models.aria_amt import transcribe as aria

    rng = np.random.default_rng(3)
    notes, t = [], 200
    free = {}                                       # each key is let go before it's struck again
    while t < 64000:
        t += int(rng.integers(1, 60)) * 10
        p, d = int(rng.integers(40, 80)), int(rng.integers(5, 300)) * 10
        if free.get(p, 0) < t:
            notes.append((t, t + d, p, int(rng.integers(1, 25)) * 5))
            free[p] = t + d + 10
    windows = 7
    prompts = []

    def step(k, prompt):
        prompts.append(prompt)
        whole = _aria_tokens(notes, k * 10000)
        # the model carries on from its prompt: the same notes, so the same tokens in the same order
        assert sorted(map(str, prompt)) == sorted(map(str, whole[:len(prompt)])) or k == 0
        return [*prompt, *whole[len(prompt):]] + (["<E>"] if k == windows - 1 else [])

    tokens = aria.join_steps(windows, step, lambda k: [])
    found = aria.to_notes(tokens, 80000)[0]
    assert sorted(map(tuple, found)) == sorted(notes)
    assert len(prompts) == windows and prompts[0] == ["<S>"]


def test_aria_forgets_notes_invented_in_silence():
    from cbl_stems.note_models.aria_amt import transcribe as aria

    x = np.random.default_rng(0).standard_normal(480000).astype(np.float32) * 0.1
    x[160000:320000] = 0
    (a, b), = aria.silences(x)
    assert abs(a - 10000) < 100 and abs(b - 20000) < 150
    song = ["<S>", ("on", 60), ("onset", 9000), ("vel", 60), ("on", 64), ("onset", 12000), ("vel", 60),
            ("off", 60), ("onset", 15000), ("off", 64), ("onset", 16000), ("on", 67), ("onset", 25000), ("vel", 60)]
    clean = aria.without_silence(song, [(a, b)])
    assert ("on", 64) not in clean and ("on", 67) in clean and clean[4:6] == [("off", 60), ("onset", aria._nearest(a, 10, 30000))]


def test_aria_network_runs():
    from cbl_stems.note_models.aria_amt import model as net
    from cbl_stems.note_models.aria_amt import transcribe as aria

    torch.manual_seed(0)
    model = net.AriaAmt().eval()
    model.decoder.output.weight.data[aria.IDS["<E>"]] = 0
    mel = aria.LogMel("cpu")(torch.rand(1, 480000) * 0.1)
    assert mel.shape == (1, 512, 3000)
    old, aria.MAX_TOKENS = aria.MAX_TOKENS, 12
    try:
        assert len(aria.write(model, mel, ["<S>"])) <= 12
    finally:
        aria.MAX_TOKENS = old
    # one token at a time gives the same scores as all at once
    ids = torch.randint(0, 3000, (1, 9))
    with torch.no_grad():
        audio = model.encoder(mel)
        whole = model.decoder(ids, model.decoder.start(audio), 0)
        state = model.decoder.start(audio)
        model.decoder(ids[:, :5], state, 0)
        for i in range(5, 9):
            last = model.decoder(ids[:, i:i + 1], state, i)
    torch.testing.assert_close(whole, last, atol=1e-4, rtol=1e-4)


def test_muscriptor_large_loads_lean_and_the_same(tmp_path):
    from safetensors.torch import save_file

    from cbl_stems.note_models.muscriptor import transcription_model as tm

    cfg = tm._ModelConfig(dim=64, num_heads=4, num_layers=2, card=1395)
    torch.manual_seed(0)
    made = tm._build_model(torch.device("cpu"), cfg)
    save_file({k: v.contiguous().clone() for k, v in made.state_dict().items()}, str(tmp_path / "model.safetensors"))
    (tmp_path / "config.json").write_text(json.dumps(cfg.__dict__))
    path = str(tmp_path / "model.safetensors")
    usual = tm.TranscriptionModel.load_model(path, device="cpu")
    lean = tm.TranscriptionModel.load_model(path, device="cpu", lean=True)
    a, b = usual._model.state_dict(), lean._model.state_dict()
    assert a.keys() == b.keys() and all(torch.equal(a[k], b[k]) for k in a)
    assert not any(p.is_meta for p in [*lean._model.parameters(), *lean._model.buffers()])
    half = tm.TranscriptionModel.load_model(path, device="cpu", lean=True, dtype=torch.float16)._model
    assert half.linear.weight.dtype == torch.float16
    assert all(p.dtype == torch.float32 for p in half.condition_provider.parameters())
    x = (torch.rand(1, 16000 * 5) * 0.1, 16000)
    say = lambda m: [str(e)[:60] for e in m.transcribe(x, instruments=["voice"]) if "Progress" not in type(e).__name__]  # noqa: E731
    assert say(usual) == say(lean)


def test_piano_weights_are_checked(tmp_path, monkeypatch):
    import hashlib

    monkeypatch.setenv("CBL_STEMS_MODELS", str(tmp_path))
    good = b"weights" * 1000

    def fake(url, dest, progress=None, should_cancel=None):
        progress(7000, 7000, dest.name)
        dest.write_bytes(good)

    monkeypatch.setattr(note_engines.downloads, "download_url", fake)
    with pytest.raises(RuntimeError, match="didn't download correctly"):
        note_engines.piano_weights("bytedance", log=lambda m: None)
    assert not note_engines.ready("bytedance")
    monkeypatch.setitem(note_engines.PIANO_FILES, "bytedance",
                        ("bytedance/x.pth", "http://x", "md5:" + hashlib.md5(good).hexdigest()))
    assert note_engines.piano_weights("bytedance", log=lambda m: None).read_bytes() == good
    assert note_engines.ready("bytedance") and not note_engines.ready("aria-amt")


# --- the notes found only for the chords (0.13.1) ---------------------------------------
def test_the_chords_notes_stay_hidden_until_asked_for(song, fake_engines, monkeypatch):
    from cbl_stems import chords

    monkeypatch.setattr(note_engines, "STEM_DEFAULTS", {"bass": "muscriptor-small"})
    logged = []
    assert list(chords.song_notes(song, logged.append)) == ["bass"]
    assert logged == ["Listening to the bass for the chords"]
    assert notes.available(song) == [] and notes.read(song, "bass") is None      # nothing in the piano roll

    def not_again(*a, **k):
        raise AssertionError("found twice")

    monkeypatch.setattr(note_engines, "find", not_again)
    assert list(chords.song_notes(song, logged.append)) == ["bass"]              # kept for the next time
    with TestClient(__import__("cbl_stems.server", fromlist=["create_app"]).create_app(JobManager(run_fn=lambda *a: ""))) as c:
        listed = c.get(f"/api/songs/{song}/notes").json()
        assert listed["available"] == [] and listed["at_once"] == ["bass"]
    assert notes.transcribe(song, ["bass"]) == ["bass"]                           # asked for: there at once
    assert notes.read(song, "bass")["engine"] == "muscriptor-small"


def test_notes_after_separating_only_when_ticked(song):
    import time

    from cbl_stems.server import create_app

    done = []

    def work(job, *a):
        done.append(job.kind)
        return "test-model"

    def wait(kinds):
        end = time.time() + 5
        while time.time() < end and (len(done) < len(kinds) or any(
                j["state"] in ("queued", "running") for j in c.get("/api/jobs").json())):
            time.sleep(0.02)
        assert done == kinds
        done.clear()

    with TestClient(create_app(JobManager(run_fn=work))) as c:
        jobs = c.app.state.jobs
        jobs.submit(song, "test-model", kind="separate")
        wait(["separate", "analyse"])
        jobs.submit(song, "test-model", kind="separate", payload={"find_notes": True})
        wait(["separate", "analyse", "notes"])
