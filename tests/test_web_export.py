"""Export for web: the package a song becomes, and the website around it."""

import base64
import gzip
import json

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from cbl_stems import library, web_export
from cbl_stems.jobs import JobManager
from cbl_stems.server import create_app

RUN = "test-model"


@pytest.fixture
def ready(song):
    """The song with beats, a key, chords, bass notes and private things that must stay at home."""
    folder = library.song_dir(song)
    beats = [round(0.25 * i, 3) for i in range(8)]
    tempo = {"bpm": 240, "steady": True, "beats_per_bar": 4, "time_signature": "4/4", "min_bpm": 240, "max_bpm": 240}
    grid = {"beats": beats, "downbeats": beats[::4], "beat_numbers": [1, 2, 3, 4] * 2, "tempo": tempo}
    (folder / "analysis.json").write_text(json.dumps({
        **grid, "duration": 2, "key": {"name": "D major", "confidence": 0.9, "alternative": "B minor"},
        "chords": {"segments": [{"start": 0, "end": 2, "chord": "D", "root": "D", "bass": None}]},
        "chord_sets": {"v1": {}, "jiang": {}}, "metre": "4/4", "metres": {"4/4": {**grid, "label": "4/4"}, "3/4": {**grid, "label": "3/4"}}}))
    (folder / "notes").mkdir()
    (folder / "notes" / "bass.json").write_text(json.dumps({"stem": "bass", "start": 0, "notes": [[0.0, 0.5, 38, 0.8], [0.5, 1.0, 45, 0.8]]}))
    return song


def _packed(path):
    return json.loads(gzip.decompress(base64.b64decode(json.loads(path.read_text())["gz"])))


def test_package(ready):
    out = web_export.export_web(ready, RUN, mixer={}, transpose=-2, capo=1, log=lambda m: None)
    site = web_export.web_dir()
    d = site / "songs" / "my-song"
    assert out["folder"] == str(site) and out["song_folder"] == str(d)
    song = json.loads((d / "song.json").read_text())
    tracks = library.playing_tracks(library.run_info(ready, RUN), {})
    assert sorted(p.stem for p in (d / "audio").iterdir()) == sorted(tracks) == sorted(song["samples"])
    # the MP3s: 128 kbps, the same length and in time with the stems
    x, sr = sf.read(str(library.stem_file(ready, RUN, "bass")), dtype="float32")
    mp3 = d / "audio" / "bass.mp3"
    y, _ = sf.read(str(mp3), dtype="float32")
    assert song["samples"]["bass"] == len(x) == len(y)
    lag = np.fft.irfft(np.fft.rfft(y[:, 0], 2 ** 18) * np.conj(np.fft.rfft(x[:, 0], 2 ** 18)))
    assert np.argmax(lag) == 0
    assert mp3.stat().st_size * 8 / (len(x) / sr) == pytest.approx(128_000, rel=0.06)
    # opens in the key given; only the chosen chords and time signature travel
    s = song["song"]
    assert s["project"]["ui"] == {"transpose": -2, "capo": 1, "metre": "4/4"}
    assert "chord_sets" not in s["analysis_full"] and list(s["analysis_full"]["metres"]) == ["4/4"]
    assert song["notes"]["engines"] == {"bass": "basic_pitch"} and "drums" not in song["notes"]["pitched"]
    # nothing about this computer in it
    everything = "".join(p.read_text() for p in d.rglob("*.json"))
    assert str(library.library_dir()) not in everything and "source.wav" not in everything
    # scores and MIDI in every key
    pack = _packed(d / "scores" / "bass.json")
    assert set(pack["midi"]) == {str(k) for k in range(-6, 7)} and len(pack["scores"]) == 39
    assert "<score-partwise" in pack["scores"]["1|-2"]["musicxml"] and base64.b64decode(pack["midi"]["0"])[:4] == b"MThd"
    # the site around it
    assert (site / "index.html").is_file() and (site / "alphatab" / "font").is_dir() and "<?php" in (site / "songs.php").read_text()
    listed = json.loads((site / "songs" / "songs.json").read_text())
    assert [(x["slug"], x["key"], x["bpm"], x["transpose"]) for x in listed] == [("my-song", "D major", 240, -2)]


def test_export_again_replaces_it_and_a_cancel_leaves_the_old_one(ready):
    web_export.export_web(ready, RUN, log=lambda m: None)
    d = web_export.web_dir() / "songs" / "my-song"
    (d / "old.txt").write_text("x")
    with pytest.raises(web_export.Cancelled):
        web_export.export_web(ready, RUN, should_cancel=lambda: True, log=lambda m: None)
    assert (d / "old.txt").exists() and [p.name for p in d.parent.iterdir() if p.is_dir()] == ["my-song"]
    web_export.export_web(ready, RUN, log=lambda m: None)
    assert not (d / "old.txt").exists()


def test_a_song_without_analysis_or_notes(song):
    web_export.export_web(song, RUN, log=lambda m: None)
    d = web_export.web_dir() / "songs" / "my-song"
    data = json.loads((d / "song.json").read_text())
    assert data["song"]["analysis_full"] is None and data["cifra"]["cifra"] is None and data["notes"]["engines"] == {}
    assert not (d / "scores").exists() and not (d / "charts.json").exists()


def test_folder_names_are_plain():
    assert web_export.web_name("harpa-crista-nº-515---coração") == "harpa-crista-no-515-coracao"
    assert web_export.web_name("主").startswith("song-")


def test_from_the_app(ready):
    jobs = JobManager()
    with TestClient(create_app(jobs)) as c:
        has = c.post(f"/api/songs/{ready}/web/check", json={"run": RUN}).json()
        assert has["notes"] == ["bass"] and has["analysed"] and not has["lyrics"] and has["name"] == "my-song"
        assert c.post(f"/api/songs/{ready}/web", json={"run": "nope"}).status_code == 404
        assert c.post(f"/api/songs/{ready}/web", json={"run": RUN, "mixer": {}, "transpose": 1}).status_code == 200
        assert jobs.wait_idle(60)
        job = c.get("/api/jobs").json()[-1]
        assert (job["kind"], job["state"]) == ("web", "done"), job["error"]
        assert c.get("/web-preview/").status_code == 200    # "Try it here"
        assert c.get("/web-preview/songs/my-song/song.json").json()["song"]["project"]["ui"]["transpose"] == 1
