import pytest

from cbl_stems import library

from .conftest import write_wav


def test_import_copies_and_records_title(home, tmp_path):
    src = write_wav(tmp_path / "Falai Pelas Montanhas.wav")
    slug = library.import_file(src, src.name)
    assert slug == "falai-pelas-montanhas"
    assert src.exists()  # the original is left alone
    info = library.song_details(slug)
    assert info["title"] == "Falai Pelas Montanhas"
    assert info["source_file"] == "source.wav"
    assert info["duration"] == pytest.approx(2.0)
    assert info["runs"] == [] and info["run"] is None


def test_same_title_gets_a_new_folder(home, tmp_path):
    src = write_wav(tmp_path / "Song.wav")
    assert library.import_file(src, "Song.wav") == "song"
    assert library.import_file(src, "Song.wav") == "song-2"


def test_rejects_unknown_types_and_bad_names(home, tmp_path):
    bad = tmp_path / "notes.txt"
    bad.write_text("hi")
    with pytest.raises(ValueError):
        library.import_file(bad, "notes.txt")
    for name in ["..", "../data", "a/b", ""]:
        with pytest.raises(KeyError):
            library.song_dir(name)


def test_runs_and_project(song):
    info = library.song_details(song)
    assert info["run"] == "test-model"
    run = info["runs"][0]
    assert run["stems"] == ["vocals", "bass", "drums", "other"]  # display order
    assert run["gain_db"] == -2.0
    library.update_project(song, {"mixer": {"master_db": -3}, "not_allowed": 1})
    project = library.song_details(song)["project"]
    assert project["mixer"] == {"master_db": -3}
    assert "not_allowed" not in project
    assert project["title"] == "My Song"  # kept


def test_excerpt_runs_come_after_full_runs(song):
    folder = library.song_dir(song)
    ex = folder / "stems" / "test-model__excerpt-0s-30s"
    ex.mkdir()
    (ex / "bass.flac").write_bytes((folder / "stems" / "test-model" / "bass.flac").read_bytes())
    runs = library.song_details(song)["runs"]
    assert [r["excerpt"] for r in runs] == [False, True]


def test_remove_moves_to_trash(song, home):
    moved = library.remove_song(song)
    assert moved.parent == home / "trash" and moved.is_dir()
    assert library.list_songs() == []
