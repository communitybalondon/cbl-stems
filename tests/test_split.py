"""Splitting the guitar and the keys further (the models are replaced by stand-ins)."""

import json

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from cbl_stems import audio_io, export, library, note_engines, notes, pitch_hq, split
from cbl_stems.jobs import JobManager
from cbl_stems.server import create_app

from .conftest import SR, write_wav

SECONDS = 30
RUN = "six"


def _tone(freq, seconds=SECONDS, amp=0.2, start=0.0, end=None):
    t = np.arange(int(SR * seconds)) / SR
    x = amp * np.sin(2 * np.pi * freq * t)
    x[(t < start) | (t >= (end or seconds))] = 0
    return np.stack([x, 0.6 * x]).astype(np.float32)


ORGAN, PIANO, SYNTH = _tone(330), _tone(880, start=6, end=20), _tone(2500, amp=0.004)
ELECTRIC, ACOUSTIC = _tone(220), _tone(1500, amp=0.1)
VOICE = _tone(500, amp=0.1)
SOUNDS = {"organ": ORGAN, "piano": PIANO, "synth": SYNTH, "digital-piano": np.zeros_like(ORGAN),
          "electric-guitar": ELECTRIC, "acoustic-guitar": ACOUSTIC}
DOWN = 10 ** (-3 / 20)      # the stems were turned down 3 dB when written


@pytest.fixture
def six(home, tmp_path):
    slug = library.import_file(write_wav(tmp_path / "Band.wav"), "Band.wav")
    folder = library.song_dir(slug)
    d = folder / "stems" / RUN
    d.mkdir(parents=True)
    stems = {"vocals": VOICE, "guitar": ELECTRIC + ACOUSTIC, "piano": PIANO, "other": ORGAN + SYNTH,
             "bass": _tone(60), "drums": _tone(5000, amp=0.05)}
    audio_io.write_flac(folder / "source.flac", sum(stems.values()), SR)
    (folder / "source.wav").unlink()
    library.update_project(slug, {"source": {"file": "source.flac", "duration": SECONDS}})
    for n, x in stems.items():
        audio_io.write_flac(d / f"{n}.flac", x * DOWN, SR)
    (d / "run.json").write_text(json.dumps({
        "model_id": RUN, "model_name": "Six", "stems": list(stems), "sample_rate": SR, "gain_db": -3.0,
        "audio_seconds": SECONDS, "finished_at": "2026-12-25T10:00:00+00:00"}))
    return slug


@pytest.fixture
def models(monkeypatch):
    """Stand-in models that know the answer; `calls` is what was run, and what it listened to."""
    calls = []

    def fake(name, audio, device, *, progress=None, should_cancel=None, log=print):
        calls.append((name, float(np.sqrt((audio ** 2).mean()))))
        if progress:
            progress(1.0)
        return SOUNDS[name] * 0.9

    monkeypatch.setattr(split, "estimate", fake)
    return calls


def _load(slug, track):
    return audio_io.load(library.stem_file(slug, RUN, track), SR)


def _db(x, ref):
    return 10 * np.log10(((x ** 2).mean() + 1e-15) / (ref ** 2).mean())


def test_sharing_out_in_blocks_is_the_same_as_in_one_go(monkeypatch):
    rng = np.random.default_rng(0)
    n = SR * 20 + 777
    a, b = (rng.standard_normal((2, n)).astype(np.float32) * 0.1 for _ in range(2))
    stem = a + b
    ests = {"a": a * 0.8, "b": b * 0.5}
    monkeypatch.setattr(split, "BLOCK_FRAMES", 100)
    blocks = split.share_out(stem, ests, "rest")
    monkeypatch.setattr(split, "BLOCK_FRAMES", 10 ** 5)
    whole = split.share_out(stem, ests, "rest")
    for k in ("a", "b", "rest"):
        np.testing.assert_allclose(blocks[k], whole[k], atol=1e-5)
    np.testing.assert_allclose(sum(blocks.values()), stem, atol=1e-5)


def test_guitar(six, models):
    data = split.split(six, RUN, "guitar", log=lambda m: None)
    assert data["parts"] == ["electric-guitar", "acoustic-guitar"] and data["adds_up_db"] < -80
    guitar = _load(six, "guitar")
    parts = {p: _load(six, p) * 10 ** (-data["gain_db"] / 20) for p in data["parts"]}
    assert _db(sum(parts.values()) - guitar, guitar) < -80            # they add up to the stem as written
    assert _db(parts["electric-guitar"] - ELECTRIC * DOWN, guitar) < -40
    # The guitar models listen to the guitar stem at its level in the song
    assert models[0][1] == pytest.approx(np.sqrt(((ELECTRIC + ACOUSTIC) ** 2).mean()), rel=1e-3)
    run = library.run_info(six, RUN)
    assert run["stems"] == ["vocals", "guitar", "piano", "bass", "drums", "other"]   # analysis etc. unchanged
    assert library.playing_tracks(run, {}) == run["stems"]
    assert library.playing_tracks(run, {"split": ["guitar"]}) == \
        ["vocals", "electric-guitar", "acoustic-guitar", "piano", "bass", "drums", "other"]


def test_keys_fold_the_nearly_empty_parts_into_the_rest(six, models):
    data = split.split(six, RUN, "keys", log=lambda m: None)
    assert data["parts"] == ["keys-piano", "keys-organ", "keys-rest"]
    assert sorted(data["folded"]) == ["keys-electric-piano", "keys-synth"]
    whole = _load(six, "piano") + _load(six, "other")
    parts = {p: _load(six, p) * 10 ** (-data["gain_db"] / 20) for p in data["parts"]}
    assert _db(sum(parts.values()) - whole, whole) < -80
    assert _db(parts["keys-organ"] - ORGAN * DOWN, whole) < -30
    # The keys models listen to the whole song, not the stems
    song = audio_io.load(library.song_dir(six) / "source.flac", SR)
    assert models[0][1] == pytest.approx(np.sqrt((song ** 2).mean()), rel=1e-3)
    tracks = library.playing_tracks(library.run_info(six, RUN), {"split": ["keys"]})
    assert tracks == ["vocals", "guitar", "keys-piano", "keys-organ", "keys-rest", "bass", "drums"]


def test_other_instruments_are_quick_the_second_time(six, models):
    split.split(six, RUN, "keys", ["organ", "synth"], log=lambda m: None)
    assert [m for m, _ in models] == ["organ", "synth"]
    assert library.run_info(six, RUN)["heard"] == {"keys": ["organ", "synth"]}
    notes.notes_dir(six).mkdir()
    (notes.notes_dir(six) / "keys-organ.json").write_text("{}")
    (notes.notes_dir(six) / "piano.json").write_text("{}")
    data = split.split(six, RUN, "keys", ["organ", "piano"], log=lambda m: None)
    assert [m for m, _ in models] == ["organ", "synth", "piano"]          # the organ wasn't run again
    assert data["parts"] == ["keys-piano", "keys-organ", "keys-rest"]
    assert notes.available(six) == ["piano"]                               # notes of the old parts are gone


def test_a_short_solo_keeps_its_track():
    quiet = {"a": _tone(300), "b": _tone(900, amp=0.0005)}
    assert split.nearly_empty(quiet) == ["b"]
    intro = {"a": _tone(300, 200, start=12), "b": _tone(900, 200, end=12)}   # 12 s of 200, but on its own
    assert split.nearly_empty(intro) == []


def test_bad_requests():
    with pytest.raises(ValueError):
        split.models_for("drums")
    with pytest.raises(ValueError):
        split.models_for("keys", [])
    with pytest.raises(ValueError):
        split.models_for("keys", ["kazoo"])
    assert split.models_for("guitar", ["electric-guitar"]) == ["electric-guitar", "acoustic-guitar"]


def test_separating_again_forgets_the_parts(six, models):
    split.split(six, RUN, "guitar", log=lambda m: None)
    split.forget(library.song_dir(six) / "stems" / RUN)
    assert library.run_info(six, RUN)["splits"] == {} and library.run_info(six, RUN)["heard"] == {}


def test_group_mute_solo_and_mix(six, models):
    split.split(six, RUN, "guitar", log=lambda m: None)
    split.split(six, RUN, "keys", log=lambda m: None)
    run = library.run_info(six, RUN)
    mixer = {"split": ["guitar", "keys"], "stems": {}}
    tracks = library.playing_tracks(run, mixer)

    def on(**stems):
        return export.audible_stems({"stems": {k.replace("_", "-"): v for k, v in stems.items()}}, tracks)

    assert "electric-guitar" not in on(guitar={"mute": True}) and "keys-organ" in on(guitar={"mute": True})
    assert on(keys={"solo": True}, keys_rest={"mute": True}) == ["keys-piano", "keys-organ"]
    assert on(keys_organ={"solo": True}, keys={"mute": True}) == ["keys-organ"]
    assert export.mix_label({"stems": {"guitar": {"mute": True}}}, tracks) == "mix without guitar"
    assert export.mix_label({"stems": {"acoustic-guitar": {"mute": True}}}, tracks) == "mix without acoustic guitar"

    # Everything at 0 dB, split or not, is the same mix
    a = export.export(six, RUN, kind="mix", mixer=mixer, fmt="flac")
    a = audio_io.load(export.export_path(six, a["files"][0]), SR)
    b = export.export(six, RUN, kind="mix", mixer={}, fmt="wav")
    b = audio_io.load(export.export_path(six, b["files"][0]), SR)
    assert _db(a - b, b) < -80
    # The group's fader and pan work on top of its parts'
    m = {"split": ["guitar"], "stems": {"guitar": {"volume_db": -6, "pan": 0.5, "solo": True}}}
    c = export.export(six, RUN, kind="mix", mixer=m, fmt="wav")
    c = audio_io.load(export.export_path(six, c["files"][0]), SR)
    d = export.export(six, RUN, kind="mix", mixer={**m, "split": []}, fmt="wav")
    d = audio_io.load(export.export_path(six, d["files"][0]), SR)
    assert _db(c - d, d) < -80
    # Stem files are named in plain words
    files = export.export(six, RUN, kind="stems", mixer=mixer)["files"]
    assert "Band - electric guitar.wav" in files and "Band - keys rest.wav" in files and len(files) == 8


def test_parts_find_notes_like_their_stem(six, models, monkeypatch):
    monkeypatch.setattr(note_engines, "STEM_DEFAULTS", {"piano": "transkun"})
    assert note_engines.default_for("keys-electric-piano") == "transkun"
    assert note_engines.default_for("keys-organ") == "basic_pitch"
    assert "transkun" in note_engines.for_stem("keys-piano") and "transkun" not in note_engines.for_stem("keys-rest")
    split.split(six, RUN, "guitar", log=lambda m: None)
    assert notes.transcribe(six, ["acoustic-guitar"], RUN, engine="basic_pitch", log=lambda m: None) == ["acoustic-guitar"]
    assert notes.available(six) == ["acoustic-guitar"]
    pitch_hq.render(six, RUN, -1, False, ["drums"], ["electric-guitar", "drums"], log=lambda m: None)
    st = pitch_hq.status(six, RUN, -1, False, ["drums"], ["electric-guitar", "drums"])
    assert st["ready"] and st["stems"] == ["electric-guitar"]


def test_job_and_endpoints(six, models):
    jobs = JobManager()
    with TestClient(create_app(jobs)) as c:
        body = {"slugs": [six], "kind": "split", "run": RUN, "stems": ["keys"], "look_for": ["organ"]}
        assert c.post("/api/jobs", json={**body, "look_for": []}).status_code == 400
        assert c.post("/api/jobs", json={**body, "stems": ["bass"]}).status_code == 400
        assert c.post("/api/jobs", json={**body, "run": "nope"}).status_code == 404
        library.update_project(six, {"mixer": {"master_db": -3, "stems": {"bass": {"volume_db": -2}}}})
        assert len(c.post("/api/jobs", json=body).json()["added"]) == 1
        assert jobs.wait_idle(60)
        job = c.get("/api/jobs").json()[-1]
        assert (job["state"], job["kind"], job["stems"]) == ("done", "split", ["keys"])
        song = c.get(f"/api/songs/{six}").json()
        assert song["project"]["mixer"] == {"master_db": -3, "stems": {"bass": {"volume_db": -2}}, "split": ["keys"]}
        assert song["runs"][0]["splits"]["keys"]["parts"] == ["keys-organ", "keys-rest"]
        r = c.get(f"/api/songs/{six}/runs/{RUN}/keys-organ.flac")
        assert r.status_code == 200 and r.headers["content-type"] == "audio/flac"
        assert c.get("/api/split-models").json()["size_mb"] == split.MODEL_MB


def test_no_piano_stem_no_keys(song, models):
    with pytest.raises(RuntimeError, match="piano"):
        split.split(song, "test-model", "keys", log=lambda m: None)


def test_estimates_survive_the_round_trip(tmp_path):
    x = _tone(300, 2, amp=1.7)          # an estimate can go over full scale
    split._write_heard(tmp_path / "keys-organ.flac", x)
    np.testing.assert_allclose(split._read_heard(tmp_path / "keys-organ.flac"), x, atol=1e-4)
    assert sf.info(str(tmp_path / "keys-organ.flac")).subtype == "PCM_16"
