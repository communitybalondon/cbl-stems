"""The trained chord finders: names, decoding on the beat grid, picking a finder per song.
The models' weights aren't needed (the networks are checked with random weights)."""

import json

import numpy as np
import pytest
import torch
from fastapi.testclient import TestClient

from cbl_stems import analysis, chord_engines as ce, library
from cbl_stems.jobs import JobManager


@pytest.mark.parametrize("harte,key,chord,bass", [
    ("Eb:maj/3", "Eb major", "Eb/G", "G"),
    ("D#:maj/3", "B major", "D#/G", "G"),
    ("C#:min7", "B major", "C#m7", "C#"),
    ("Bb:maj/b7", "Eb major", "Bb/Ab", "Ab"),
    ("F#:sus4(b7)", None, "F#7sus4", "F#"),
    ("A:hdim7", None, "Am7b5", "A"),
    ("G:maj/2", None, "G/A", "A"),
    ("C:min/b3", "C minor", "Cm/Eb", "Eb"),
    ("E:9", None, "E9", "E"),
])
def test_names_like_the_app_writes_them(harte, key, chord, bass):
    d = ce.display(harte, key)
    assert d["chord"] == chord and d["bass"] == bass


def test_no_chord():
    assert ce.display("N", "C major")["chord"] == "N"
    assert ce.display("X", None)["chord"] == "N"


def test_btc_labels_cover_the_large_vocabulary():
    labels = ce.btc_labels()
    assert len(labels) == 170 and labels[0] == "C:min" and labels[1] == "C:maj" and labels[-1] == "N"


def test_changes_land_on_beats_and_prefer_downbeats():
    frame = 0.05
    n = 200                                    # 10 s
    beats = np.arange(0.5, 10, 0.5)            # 120 bpm, 4/4
    numbers = [(i % 4) + 1 for i in range(len(beats))]
    logprob = np.full((n, 3), -8.0)
    logprob[:, 0] = -9.0                       # "N" never wins
    logprob[:int(4.3 / frame), 1] = 0.0        # chord A until 4.3 s
    logprob[int(4.3 / frame):, 2] = 0.0        # chord B from 4.3 s (a little before beat 1 at 4.5 s)
    segs = ce.decode(["N", "A", "B"], logprob, frame, beats, numbers, 4, 10.0)
    assert [s[2] for s in segs] == ["A", "B"]
    assert segs[1][0] == 4.5                   # moved onto the downbeat, not 4.3 s
    marks = ce.beat_frame_marks(n, frame, beats, numbers, 4)
    assert marks[0] == 1 and marks[int(round(0.5 / frame))] == 2 and marks[int(round(1.5 / frame))] == 3
    assert marks[int(round(1.0 / frame))] == 4 and marks[int(round(0.75 / frame))] == 0


def test_jiang_network_shapes_and_vocabulary():
    from cbl_stems.chord_models.jiang import chordnet

    chords = chordnet.known_chords()
    names = {name for _, name in chords}
    assert chords[0][1] == "N" and {"Eb:maj/3", "C:sus2", "G:7", "A:min7"} <= names
    net = chordnet.ChordNet().eval()
    spec = torch.rand(40, 288)
    probs = net.inference(spec)
    assert [p.shape[0] for p in probs] == [40] * 6
    got, logprob = chordnet.chord_log_probs(probs, chords)
    assert logprob.shape == (40, len(got)) and np.isfinite(logprob).all()


def test_btc_network_runs():
    from cbl_stems.chord_models.btc.model import BTC_model

    model = BTC_model(config=ce.BTC_CONFIG).eval()
    with torch.no_grad():
        h, _ = model.self_attn_layers(torch.rand(1, 108, 144))
        out = model.output_layer.output_projection(h)
    assert out.shape == (1, 108, 170)


def test_wrong_download_is_refused(home, monkeypatch, tmp_path):
    monkeypatch.setenv("CBL_STEMS_MODELS", str(tmp_path / "models"))
    monkeypatch.setattr(ce.downloads, "download_url", lambda url, path, **kw: path.write_bytes(b"not the model"))
    with pytest.raises(RuntimeError, match="didn't download correctly"):
        ce.ensure_weights("btc", log=lambda m: None)
    assert not (tmp_path / "models" / "chords" / "btc" / "btc_model_large_voca.pt").exists()


# --- per song ---------------------------------------------------------------------------
def _analysed(slug):
    folder = library.song_dir(slug)
    beats = [round(0.5 * i, 3) for i in range(1, 8)]
    (folder / "analysis.json").write_text(json.dumps({
        "version": 1, "beats": beats, "beat_numbers": [(i % 4) + 1 for i in range(7)],
        "tempo": {"bpm": 120, "beats_per_bar": 4}, "key": {"name": "C major"},
        "chords": {"segments": [{"start": 0.5, "end": 2.0, "chord": "C"}], "source": "stems", "method": "v1"},
    }))


def _fake_find(engine, mono, beats, numbers, bpb, key, device, log=print, should_cancel=None):
    chord = {"jiang": "Am7", "btc": "Am"}[engine]
    return {"segments": [{"start": beats[0], "end": beats[-1], "chord": chord}], "engine": engine,
            "method": engine, "source": "full mix"}


def _fake_note_chords(slug, grid, key_name, log):
    return {"v1notes": {"segments": [{"start": 0.5, "end": 3.5, "chord": "Cadd9"}], "engine": "v1notes"}}


@pytest.fixture
def fake_finders(monkeypatch):
    monkeypatch.setattr(ce, "find", _fake_find)
    monkeypatch.setattr(analysis, "note_chords", _fake_note_chords)


def test_find_chords_for_a_song_analysed_before(song, fake_finders):
    _analysed(song)
    result = analysis.find_chords(song, "cpu", log=lambda m: None)
    assert set(result["chord_sets"]) == {"v1", "v1notes", "jiang", "btc"}
    assert result["chord_engine"] == "v1"                  # Original stays the song's chords
    assert result["chords"]["segments"][0]["chord"] == "C"
    assert analysis.use_chords(song, "jiang")["chords"]["segments"][0]["chord"] == "Am7"
    analysis.find_chords(song, "cpu", log=lambda m: None)  # running it again keeps the choice
    assert analysis.read(song)["chord_engine"] == "jiang"


def test_new_songs_start_with_original_plus_notes():
    sets = {"v1": {}, "v1notes": {}, "jiang": {}, "btc": {}}
    assert analysis.chord_engines_default(sets) == "v1notes"
    assert analysis.chord_engines_default(sets, "btc") == "btc"                  # the song's own choice
    assert analysis.chord_engines_default({"v1": {}, "jiang": {}}) == "v1"       # no piano or bass notes


def test_a_finder_that_fails_is_left_out(song, monkeypatch):
    _analysed(song)
    monkeypatch.setattr(analysis, "note_chords", _fake_note_chords)

    def flaky(engine, *a, **kw):
        if engine == "btc":
            raise RuntimeError("no network")
        return _fake_find(engine, *a, **kw)

    monkeypatch.setattr(ce, "find", flaky)
    lines = []
    result = analysis.find_chords(song, "cpu", log=lines.append)
    assert set(result["chord_sets"]) == {"v1", "v1notes", "jiang"}
    assert any("Couldn't use BTC" in line for line in lines)


def test_choose_chords_endpoint_and_cifra_follows(song, monkeypatch, fake_finders):
    from cbl_stems import cifra
    from cbl_stems.server import create_app

    _analysed(song)
    analysis.find_chords(song, "cpu", log=lambda m: None)
    built = []
    monkeypatch.setattr(cifra, "build", lambda slug: built.append(slug))
    cifra.save(song, {"version": 1, "edited": False, "blocks": []})
    with TestClient(create_app(JobManager(run_fn=lambda *a: ""))) as c:
        r = c.put(f"/api/songs/{song}/chords", json={"engine": "btc"})
        assert r.status_code == 200
        assert r.json()["analysis"]["chords"]["segments"][0]["chord"] == "Am"
        assert built == [song]                               # the cifra was rebuilt with BTC's chords
        cifra.save(song, {"version": 1, "edited": True, "blocks": []})
        assert c.put(f"/api/songs/{song}/chords", json={"engine": "v1notes"}).status_code == 200
        assert built == [song]                               # edited by hand: left alone
        assert c.put(f"/api/songs/{song}/chords", json={"engine": "nope"}).status_code == 400
        assert c.get(f"/api/songs/{song}").json()["analysis_full"]["chord_engine"] == "v1notes"


# --- Original + notes ---------------------------------------------------------------------
def _tone(pcs, seconds, sr=22050, octave=4):
    t = np.arange(int(seconds * sr)) / sr
    return sum(np.sin(2 * np.pi * 440 * 2 ** ((pc - 9) / 12 + octave - 4) * t) for pc in pcs) / len(pcs)


def test_piano_notes_settle_a_chord_the_sound_leaves_open():
    """The sound has only B and F# (no third): the piano's D# makes it B major, and the
    bass notes keep it on B (not F#sus4)."""
    from cbl_stems import chords

    sr = 22050
    beats = np.arange(0, 4, 0.5)
    numbers = [(i % 4) + 1 for i in range(len(beats))]
    harmony = _tone([11, 6], 4.0)
    plain = chords.detect(harmony, None, beats, numbers, "B major")
    piano = [[0.0, 4.0, 63, 0.9], [0.0, 4.0, 59, 0.9]]       # D#4 and B3
    bass = [[0.0, 4.0, 35, 0.9]]                            # B1
    helped = chords.detect(harmony, None, beats, numbers, "B major", piano_notes=piano, bass_notes=bass)
    assert helped[0]["chord"] == "B" and helped[0]["root"] == "B"
    assert plain[0]["chord"] != "Bm"   # (the sound alone can't tell major from minor here)


def test_original_without_notes_is_unchanged():
    """No notes: the added-9th room isn't used, so Original stays exactly as before."""
    from cbl_stems import chords

    plain_labels, plain_rows, _ = chords._templates()
    ninth_labels, ninth_rows, _ = chords._templates(added_ninth=True)
    assert plain_labels == ninth_labels and not np.allclose(plain_rows, ninth_rows)
    i = plain_labels.index((0, ""))
    assert plain_rows[i][2] == 0.0          # C major: no D in the shape
