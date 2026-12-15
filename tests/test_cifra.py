import json

import pytest

from cbl_stems import cifra, library, lyrics, music


def sung(text, start=10.0, gap=0.5):
    """Whisper-like words, one every `gap` seconds."""
    return [{"text": w, "start": start + i * gap, "end": start + i * gap + 0.4} for i, w in enumerate(text.split())]


def test_transpose_chords_and_keys():
    assert music.transpose_chord("F#m7/C#", 1, True) == "Gm7/D"
    assert music.transpose_chord("G", 2, False) == "A"
    assert music.transpose_chord("Bbsus2", -3, False) == "Gsus2"
    assert music.transpose_key("Eb major", 2) == "F major"
    assert music.transpose_key("A major", 1) == "Bb major"
    assert music.transpose_key("C# minor", 0) == "C# minor"


def test_pasted_lyrics_get_times_even_with_whisper_mistakes():
    heard = sung("noite feliz noite de paz tudo dorme so velha")    # 'só' heard as 'so'; 'vela' as 'velha'
    pasted = lyrics.parse_pasted("[Verso 1]\nNoite feliz, noite de paz\n\nTudo dorme, só vela")
    assert [b["type"] for b in pasted] == ["section", "line", "break", "line"]
    aligned = lyrics.align(pasted, heard)
    line2 = aligned[3]["words"]
    assert [w["text"] for w in line2] == ["Tudo", "dorme,", "só", "vela"]
    assert line2[0]["start"] == pytest.approx(12.5)
    assert line2[2]["matched"]                     # accents don't matter
    assert line2[3]["start"] > line2[2]["start"]   # unmatched word gets a time in between/after


def make_blocks():
    return [
        {"type": "section", "text": "Verso"},
        {"type": "line", "words": [dict(w) for w in sung("Noite feliz noite de paz", 10.0)]},
        {"type": "line", "words": [dict(w) for w in sung("Tudo dorme só vela", 20.0)]},
    ]


def names(word):
    return [c["c"] for c in cifra.chords_of(word)]


def test_chords_go_on_the_right_words_and_interludes():
    changes = [(0.0, "G"), (4.0, "C"), (9.0, "D"), (11.0, "G"), (12.2, "D"), (19.5, "C"), (30.0, "G")]
    out = cifra.place_chords(make_blocks(), changes)
    kinds = [b["type"] for b in out]
    assert kinds == ["section", "instrumental", "line", "line", "instrumental"]
    assert out[1]["chords"] == ["G", "C"]           # intro, before the 1.2 s pickup window
    line1 = out[2]["words"]
    assert names(line1[0]) == ["D"]              # 9.0 is within the pickup before 10.0
    assert names(line1[2]) == ["G"]              # 11.0 -> 'noite' at 11.0
    assert names(line1[4]) == ["D"]              # 12.2 -> 'paz' at 12.0 (chord slightly late is fine)
    assert names(out[3]["words"][0]) == ["C"]    # 19.5 -> first word of line 2
    assert out[4]["chords"] == ["G"]                # after the last line


def test_text_and_pdf_with_capo():
    c = {"title": "Noite Feliz", "key": "C major", "bpm": 72, "time_signature": "3/4",
         "blocks": cifra.place_chords(make_blocks(), [(9.5, "C"), (11.0, "G7"), (20.0, "F")])}
    text = cifra.render_text(c, transpose=2, capo=2)
    lines = text.splitlines()
    assert lines[0] == "Noite Feliz"
    assert "Key: D major (Capo 2: C shapes)" in lines[1]
    # with capo 2 in D, the shapes are back in C
    chord_line = lines[lines.index("Noite feliz noite de paz") - 1]
    assert chord_line.startswith("C") and "G7" in chord_line
    assert chord_line.index("G7") == "Noite feliz noite".index("noite")
    pdf = cifra.render_pdf(c, transpose=1)
    assert pdf[:4] == b"%PDF" and len(pdf) > 1000


def test_cifra_api(home, tmp_path):
    from fastapi.testclient import TestClient

    from cbl_stems.jobs import JobManager
    from cbl_stems.server import create_app

    from .conftest import write_wav

    slug = library.import_file(write_wav(tmp_path / "Song.wav"), "Song.wav")
    folder = library.song_dir(slug)
    (folder / "analysis.json").write_text(json.dumps({
        "key": {"name": "G major"}, "tempo": {"bpm": 80, "time_signature": "4/4"},
        "chords": {"segments": [{"start": 9.6, "end": 12, "chord": "G"}, {"start": 12, "end": 20, "chord": "D"}]}}))

    def fake_lyrics(job, progress, should_cancel, log):
        old = lyrics.read(job.slug) or {}
        lyrics.write(job.slug, {"words": sung("one two three four five six"), "lines": [{"first": 0, "last": 5}],
                                "pasted_text": old.get("pasted_text", "")})
        cifra.build(job.slug)
        return ""

    jobs = JobManager(run_fn=fake_lyrics)
    with TestClient(create_app(jobs)) as c:
        r = c.get(f"/api/songs/{slug}/cifra").json()
        assert r["cifra"] is None and not r["has_words"]
        r = c.post(f"/api/songs/{slug}/lyrics", json={"text": "One two three\nfour five six"}).json()
        assert r["needs_transcription"]
        c.post("/api/jobs", json={"slugs": [slug], "kind": "lyrics", "language": "en"})
        assert jobs.wait_idle()
        got = c.get(f"/api/songs/{slug}/cifra").json()
        blocks = got["cifra"]["blocks"]
        assert names(blocks[0]["words"][0]) == ["G"]
        # lyrics pasted earlier are used: two lines
        r = c.post(f"/api/songs/{slug}/cifra/rebuild").json()
        assert [b["type"] for b in r["blocks"]] == ["line", "line"]
        blocks = r["blocks"]
        blocks[1]["words"][0]["chords"] = ["Em"]
        saved = c.put(f"/api/songs/{slug}/cifra", json={"blocks": blocks}).json()
        assert saved["edited"]
        assert "Em" in c.get(f"/api/songs/{slug}/cifra.txt?transpose=0").text
        pdf = c.get(f"/api/songs/{slug}/cifra.pdf?transpose=2&download=true")
        assert pdf.content[:4] == b"%PDF" and "attachment" in pdf.headers["content-disposition"]


def test_lyrics_subprocess_reports_errors_and_progress(home, tmp_path, monkeypatch):
    """The child process runs `python -m cbl_stems.lyrics`; without stems it must fail with a clear message."""
    from .conftest import write_wav

    slug = library.import_file(write_wav(tmp_path / "Song.wav"), "Song.wav")
    with pytest.raises(RuntimeError, match="Separate the song first"):
        lyrics.transcribe_in_subprocess(slug, None, log=lambda t: None)


def test_syllables_and_chords_inside_words():
    assert cifra.syllable_starts("acolhe") == [0, 1, 3]
    assert cifra.syllable_starts("Salvador") == [0, 3, 5]
    assert cifra.syllable_starts("que") == [0]
    word = {"text": "acolhe", "start": 14.0, "end": 15.6, "syl": [14.0, 14.4, 15.0]}
    line = [{"type": "line", "words": [word, {"text": "a", "start": 15.7, "end": 16.0}]}]
    out = cifra.place_chords(line, [(14.0, "C"), (14.45, "F"), (15.7, "G")])
    assert out[0]["words"][0]["chords"] == [{"c": "C", "i": 0}, {"c": "F", "i": 1}]
    chords, words = cifra._text_pair(out[0]["words"], lambda c: c)
    assert words.startswith("acolhe") and chords.index("F") == 2   # pushed one space after "C", still over "co"


def test_chordpro_round_trip_and_retiming():
    line = {"type": "line", "words": [
        {"text": "Cantai", "start": 7.5, "end": 9.2, "chords": [{"c": "C", "i": 0}]},
        {"text": "Salvador", "start": 9.6, "end": 11.0, "chords": [{"c": "G", "i": 3}]}]}
    text = cifra.to_chordpro(line)
    assert text == "[C]Cantai Sal[G]vador"
    same = cifra.from_chordpro("[C]Cantai Sal[F]vador [G]", line)
    assert same["words"][0]["start"] == 7.5 and same["words"][1]["chords"][0] == {"c": "F", "i": 3}
    assert same["words"][1]["chords"][-1] == {"c": "G", "i": len("Salvador")}   # a chord on its own: after the word
    fixed = cifra.from_chordpro("[C]Cantai o grande Sal[G]vador", line)
    assert [w["text"] for w in fixed["words"]] == ["Cantai", "o", "grande", "Salvador"]
    assert fixed["words"][0]["start"] == 7.5 and fixed["words"][-1]["end"] <= 11.0


def test_heard_text_lines_and_mismatch_ratio():
    lyr = {"words": sung("Cantai que o Salvador chegou, acolhe a terra ao rei, ó vós nações", 1.0, 0.4),
           "lines": [{"first": 0, "last": 12}]}
    assert lyrics.heard_text(lyr).splitlines() == ["Cantai que o Salvador chegou", "acolhe a terra ao rei", "ó vós nações"]
    aligned = lyrics.align(lyrics.parse_pasted("Joy to the world\nCantai que o Salvador"), lyr["words"])
    assert lyrics.match_ratio(aligned) == pytest.approx(4 / 8)


def test_formatted_copy_keeps_chords_over_their_syllables():
    from cbl_stems import cifra

    data = {"title": "Song <1>", "key": "C major", "blocks": [
        {"type": "section", "text": "Verse"},
        {"type": "line", "words": [{"text": "Can", "start": 0, "end": 0.5, "chords": [{"c": "C", "i": 0}]},
                                   {"text": "tai", "start": 0.5, "end": 1, "chords": [{"c": "G", "i": 0}]}]}]}
    text = cifra.render_text(data)
    html = cifra.render_html(data)
    assert "Song &lt;1&gt;" in html and "[Verse]" in html                      # escaped title, section
    assert "Courier New" in html and "font-weight:bold;color:#b45309" in html  # fixed width; chords bold
    chord_line = next(ln for ln in text.splitlines() if "G" in ln and "C" in ln)
    assert chord_line.replace(" ", "&nbsp;") in html                           # same spacing as the text
