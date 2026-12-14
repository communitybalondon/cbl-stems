"""Library page: search (titles + lyrics), rename, and the key/speed last used."""

import json

import pytest
from fastapi.testclient import TestClient

from cbl_stems import library
from cbl_stems.jobs import JobManager

from .conftest import write_wav


@pytest.fixture
def client(home, tmp_path):
    from cbl_stems.server import create_app

    with TestClient(create_app(JobManager(run_fn=lambda *a: ""))) as c:
        slugs = {}
        for name in ("Cantai que o Salvador chegou", "O Holy Night", "Amazing Grace"):
            wav = write_wav(tmp_path / f"{name}.wav")
            slugs[name] = c.post("/api/songs", files={"file": (wav.name, wav.read_bytes())}).json()["slug"]
        folder = library.song_dir(slugs["Cantai que o Salvador chegou"])
        words = [{"text": t, "start": i, "end": i + 0.5} for i, t in enumerate("Cantai que o Salvador chegou".split())]
        (folder / "lyrics.json").write_text(json.dumps({"words": words, "lines": [{"first": 0, "last": 4}],
                                                        "pasted_text": "[Refrão]\nAcolhe a terra o Rei\nCoração aberto"}))
        folder = library.song_dir(slugs["O Holy Night"])
        (folder / "cifra.json").write_text(json.dumps({"title": "O Holy Night", "blocks": [
            {"type": "line", "words": [{"text": "Fall"}, {"text": "on"}, {"text": "your"}, {"text": "knees"}]}]}))
        c.slugs = slugs
        yield c


def test_search_titles_and_lyrics_ignoring_case_and_accents(client):
    s = client.slugs
    hits = {h["slug"]: h for h in client.get("/api/search", params={"q": "holy"}).json()}
    assert list(hits) == [s["O Holy Night"]] and hits[s["O Holy Night"]]["in_title"]

    hits = client.get("/api/search", params={"q": "coracao"}).json()            # pasted lyrics, no accents
    assert [h["slug"] for h in hits] == [s["Cantai que o Salvador chegou"]]
    assert hits[0]["line"] == "Coração aberto" and not hits[0]["in_title"]

    hits = client.get("/api/search", params={"q": "KNEES fall"}).json()         # cifra; all words, any order
    assert [h["line"] for h in hits] == ["Fall on your knees"]
    assert client.get("/api/search", params={"q": "refrão"}).json() == []      # section headings aren't lyrics
    assert client.get("/api/search", params={"q": "knees grace"}).json() == []  # every word must be in one song
    assert client.get("/api/search", params={"q": "  "}).json() == []


def test_rename_follows_into_the_cifra(client):
    slug = client.slugs["O Holy Night"]
    r = client.put(f"/api/songs/{slug}/project", json={"title": "  O Holy   Night (Eb) "})
    assert r.status_code == 200 and r.json()["title"] == "O Holy Night (Eb)"
    song = next(x for x in client.get("/api/songs").json() if x["slug"] == slug)
    assert song["title"] == "O Holy Night (Eb)" and song["slug"] == slug      # the folder stays
    assert json.loads((library.song_dir(slug) / "cifra.json").read_text())["title"] == "O Holy Night (Eb)"
    assert client.put(f"/api/songs/{slug}/project", json={"title": "   "}).status_code == 400


def test_library_shows_the_key_and_speed_last_used(client):
    slug = client.slugs["Amazing Grace"]
    song = next(x for x in client.get("/api/songs").json() if x["slug"] == slug)
    assert song["transpose"] == 0 and song["speed"] == 1.0 and not song["has_lyrics"]
    client.put(f"/api/songs/{slug}/project", json={"ui": {"transpose": -2, "speed": 0.85}})
    song = next(x for x in client.get("/api/songs").json() if x["slug"] == slug)
    assert song["transpose"] == -2 and song["speed"] == 0.85
