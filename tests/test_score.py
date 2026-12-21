"""Sheet music (M8): notes on the beat grid -> MusicXML."""

import json
import xml.etree.ElementTree as ET

import pytest
from fastapi.testclient import TestClient

from cbl_stems import library, score
from cbl_stems.jobs import JobManager

BPM = 120.0
BEAT = 60 / BPM


def grid(n_beats=64, start=0.5, label="4/4", per_bar=4):
    beats = [round(start + i * BEAT, 3) for i in range(n_beats)]
    return {"beats": beats, "downbeats": beats[::per_bar], "beat_numbers": [i % per_bar + 1 for i in range(n_beats)],
            "tempo": {"bpm": BPM if label != "6/8" else BPM / 3, "beats_per_bar": per_bar, "time_signature": label}}


@pytest.fixture
def scored(song):
    """The test song with a beat grid, chords, bass and vocal notes and a cifra."""
    d = library.song_dir(song)
    g = grid()
    analysis = {**g, "metre": "4/4", "key": {"name": "G major"},
                "chords": {"segments": [{"start": 0.5, "end": 2.5, "chord": "G"}, {"start": 2.5, "end": 4.5, "chord": "C/E"},
                                        {"start": 4.5, "end": 6.5, "chord": "D7"}]}}
    (d / "analysis.json").write_text(json.dumps(analysis))
    (d / "notes").mkdir(exist_ok=True)
    b = lambda k: 0.5 + k * BEAT  # noqa: E731  (beat k -> seconds)
    bass = [[b(0) + 0.02, b(1) - 0.05, 43, 0.8], [b(1), b(2), 47, 0.8], [b(2), b(5), 50, 0.8],  # D tied into bar 2
            [b(5), b(7.5), 52, 0.8], [b(7.5), b(8), 54, 0.8],
            [b(8), b(8.33), 43, 0.8], [b(8.33), b(8.67), 45, 0.8], [b(8.67), b(9), 47, 0.8]]  # a triplet
    vocals = [[b(0), b(1), 67, 0.8], [b(1), b(1.5), 69, 0.8], [b(1.5), b(2), 71, 0.8], [b(2), b(4), 72, 0.8]]
    for stem, notes in (("bass", bass), ("vocals", vocals)):
        (d / "notes" / f"{stem}.json").write_text(json.dumps({"stem": stem, "run": "test", "start": 0.0, "notes": notes}))
    cifra = {"blocks": [{"type": "line", "words": [
        {"text": "Glo-", "start": b(0), "syl": [b(0)]}, {"text": "amen", "start": b(1), "syl": [b(1), b(1.5)]},
        {"text": "God", "start": b(2), "syl": [b(2)]}]}]}
    (d / "cifra.json").write_text(json.dumps(cifra))
    return song


def parse(xml: str):
    root = ET.fromstring(xml.split("\n", 2)[2])
    return root, root.findall(".//measure")


def test_bass_score(scored):
    r = score.score_for(scored, "bass", simplify=0)
    root, measures = parse(r["musicxml"])
    assert r["metre"] == "4/4" and r["key"] == "G major" and r["first_beat"] == 0 and r["beat_ticks"] == 960
    assert root.find(".//fifths").text == "1" and root.find(".//clef/sign").text == "F"
    assert root.find(".//transpose/octave-change").text == "-1"              # written an octave up
    first = measures[0].findall("note")
    assert [n.find("type").text for n in first] == ["quarter", "quarter", "half"]
    assert first[0].find("pitch/step").text == "G" and first[0].find("pitch/octave").text == "3"   # G2 sounding
    # the long D is tied into bar 2
    assert first[-1].find("tie[@type='start']") is not None
    bar2 = measures[1].findall("note")
    assert bar2[0].find("tie[@type='stop']") is not None and bar2[0].find("type").text == "quarter"
    # bar 3 starts with a triplet
    bar3 = measures[2].findall("note")
    assert [n.find("time-modification/actual-notes").text for n in bar3[:3]] == ["3", "3", "3"]
    assert bar3[0].find("notations/tuplet").get("type") == "start"
    # chords above the staff, with the slash bass
    kinds = [(h.find("root/root-step").text, h.find("kind").text) for h in root.iter("harmony")]
    assert kinds[:3] == [("G", "major"), ("C", "major"), ("D", "dominant")]
    assert root.find(".//harmony/bass/bass-step").text == "E"
    # every bar adds up
    for m in measures:
        assert sum(int(n.find("duration").text) for n in m.findall("note")) == 4 * score.DIV


def test_vocal_lead_sheet_with_lyrics(scored):
    r = score.score_for(scored, "vocals", simplify=1)
    root, measures = parse(r["musicxml"])
    assert root.find(".//clef/sign").text == "G" and root.find(".//transpose") is None   # high enough: as sung
    lyrics = [(n.find("lyric/text").text, n.find("lyric/syllabic").text) for n in root.iter("note") if n.find("lyric") is not None]
    assert lyrics == [("Glo-", "single"), ("a", "begin"), ("men", "end"), ("God", "single")]


def test_key_change_and_simplify(scored):
    up = score.score_for(scored, "bass", simplify=2, transpose=2)
    root, measures = parse(up["musicxml"])
    assert up["key"] == "A major" and root.find(".//fifths").text == "3"
    assert root.find(".//harmony/root/root-step").text == "A"
    assert "time-modification" not in up["musicxml"]                         # very simple: no triplets


def test_metres():
    assert score.metre_of("6/8", 2).beat_div == 18 and score.metre_of("6/8", 2).compound
    assert score.metre_of("12/8", 4).bar_div == 72
    assert score.metre_of("3/4", 3).bar_div == 36
    assert score.metre_of("7/8", 7).beat_div == 6


def test_six_eight(scored):
    d = library.song_dir(scored)
    a = json.loads((d / "analysis.json").read_text())
    a["metres"] = {"6/8": grid(label="6/8", per_bar=2)}
    (d / "analysis.json").write_text(json.dumps(a))
    r = score.score_for(scored, "bass", metre="6/8")
    root, measures = parse(r["musicxml"])
    assert root.find(".//time/beats").text == "6" and root.find(".//time/beat-type").text == "8"
    for m in measures:
        assert sum(int(n.find("duration").text) for n in m.findall("note")) == 36


def test_syllables():
    assert score.syllables("faithful", 2) == ["faith", "ful"]
    assert score.syllables("alegria", 3) == ["a", "le", "gria"]
    assert score.syllables("come", 2, english=True) == ["come", ""]
    assert score.syllables("montanhas", 3) == ["mon", "ta", "nhas"]


def test_fold_octaves():
    ev = [(i * 12, i * 12 + 12, p) for i, p in enumerate([43, 45, 47, 59, 48, 47, 45])]
    assert [p for *_, p in score.fold_octaves(ev)] == [43, 45, 47, 47, 48, 47, 45]


def test_score_routes(scored):
    from cbl_stems.server import create_app

    c = TestClient(create_app(JobManager(run_fn=lambda *a: "")))
    r = c.get(f"/api/songs/{scored}/score/bass?simplify=1")
    assert r.status_code == 200 and r.json()["musicxml"].startswith("<?xml")
    f = c.get(f"/api/songs/{scored}/score/vocals.musicxml")
    assert f.status_code == 200 and "attachment" in f.headers["content-disposition"] and b"<lyric" in f.content
    assert c.get(f"/api/songs/{scored}/score/drums").status_code == 400
    assert c.get("/api/songs/nope/score/bass").status_code == 404
