import json

import mido
import numpy as np
import pytest

from cbl_stems import library, notes

SR = 22050


def melody(pitches, dur=0.5, amp=0.4):
    """Plucked-ish tones (with a decay) so each note has a clear start."""
    out = []
    for p in pitches:
        t = np.arange(int(SR * dur)) / SR
        f = 440 * 2 ** ((p - 69) / 12)
        tone = sum(np.sin(2 * np.pi * f * k * t) / k for k in (1, 2, 3)) * np.exp(-3 * t)
        out.append(amp * tone)
    return np.concatenate(out).astype(np.float32)


def test_basic_pitch_finds_a_bass_line():
    line = [40, 43, 45, 40, 47, 45]          # E2 G2 A2 E2 B2 A2
    found = notes.detect(melody(line), "bass")
    pitches = [n[2] for n in found]
    assert pitches == line
    starts = [n[0] for n in found]
    np.testing.assert_allclose(starts, np.arange(6) * 0.5, atol=0.06)
    # one at a time: no overlaps
    assert all(a[1] <= b[0] + 1e-6 for a, b in zip(found, found[1:]))


def test_chords_kept_on_piano():
    t = np.arange(SR) / SR
    chord = sum(np.sin(2 * np.pi * 440 * 2 ** ((p - 69) / 12) * t) for p in (60, 64, 67)) * np.exp(-2 * t) * 0.3
    found = notes.detect(chord.astype(np.float32), "piano")
    assert {60, 64, 67} <= {n[2] for n in found}


def test_legato_and_one_at_a_time():
    wobbly = [[0.0, 0.2, 60, 0.5], [0.22, 0.3, 61, 0.3], [0.32, 0.6, 60, 0.6], [0.7, 1.0, 62, 0.5]]
    assert [n[2] for n in notes.join_legato(wobbly)] == [60, 62]
    overlapping = [[0.0, 1.0, 40, 0.9], [0.5, 1.5, 47, 0.4]]
    mono = notes.one_at_a_time(overlapping)
    assert mono == [[0.0, 1.0, 40, 0.9], [1.0, 1.5, 47, 0.4]]


def test_midi_has_the_notes_at_the_right_times():
    data = notes.to_midi([[0.5, 1.0, 60, 0.5], [1.0, 2.0, 64, 1.0]], bpm=120, transpose=2)
    mid = mido.MidiFile(file=__import__("io").BytesIO(data))
    ons = []
    t = 0.0
    for msg in mido.merge_tracks(mid.tracks):
        t += mido.tick2second(msg.time, mid.ticks_per_beat, mido.bpm2tempo(120))
        if msg.type == "note_on" and msg.velocity > 0:
            ons.append((round(t, 3), msg.note))
    assert ons == [(0.5, 62), (1.0, 66)]


def test_notes_job_and_api(home, tmp_path):
    import soundfile as sf
    from fastapi.testclient import TestClient

    from cbl_stems.jobs import JobManager
    from cbl_stems.server import create_app

    from .conftest import write_wav

    slug = library.import_file(write_wav(tmp_path / "Song.wav"), "Song.wav")
    run_dir = library.song_dir(slug) / "stems" / "m"
    run_dir.mkdir(parents=True)
    audio = melody([40, 43, 45, 40])
    for stem in ("bass", "drums"):
        sf.write(str(run_dir / f"{stem}.flac"), np.stack([audio, audio], 1), SR, subtype="PCM_24")
    (run_dir / "run.json").write_text(json.dumps({"stems": ["bass", "drums"], "sample_rate": SR}))
    with TestClient(create_app(JobManager())) as c:
        listed = c.get(f"/api/songs/{slug}/notes").json()
        assert listed["available"] == [] and listed["pitched"] == ["bass"] and listed["engines"] == {}
        c.post("/api/jobs", json={"slugs": [slug], "kind": "notes"})
        assert c.app.state.jobs.wait_idle(60)
        job = c.get("/api/jobs").json()[-1]
        assert job["state"] == "done", job["error"]
        assert c.get(f"/api/songs/{slug}/notes").json()["available"] == ["bass"]
        data = c.get(f"/api/songs/{slug}/notes/bass").json()
        assert [n[2] for n in data["notes"]] == [40, 43, 45, 40]
        r = c.get(f"/api/songs/{slug}/notes/bass.mid?transpose=-12")
        assert r.content[:4] == b"MThd" and "attachment" in r.headers["content-disposition"]
        assert c.get(f"/api/songs/{slug}/notes/drums").status_code == 404
