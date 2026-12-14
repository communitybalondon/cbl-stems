import numpy as np
import pytest
import soundfile as sf

from cbl_stems import export, library


def test_pan_matches_web_audio():
    x = np.array([[1.0], [1.0]])
    np.testing.assert_allclose(export.apply_pan(x, 0), x)
    left = export.apply_pan(x, -1)          # hard left: R folds into L
    np.testing.assert_allclose(left[:, 0], [2.0, 0.0], atol=1e-7)
    right = export.apply_pan(x, 1)
    np.testing.assert_allclose(right[:, 0], [0.0, 2.0], atol=1e-7)


def test_mute_and_solo():
    stems = ["vocals", "bass", "drums"]
    assert export.audible_stems({"stems": {"vocals": {"mute": True}}}, stems) == ["bass", "drums"]
    assert export.audible_stems({"stems": {"bass": {"solo": True}, "vocals": {"mute": True}}}, stems) == ["bass"]
    assert export.mix_label({"stems": {"vocals": {"mute": True}}}, stems) == "mix without vocals"
    assert export.mix_label({"stems": {"bass": {"solo": True}}}, stems) == "mix bass only"


def _read(path):
    data, _ = sf.read(str(path), dtype="float64", always_2d=True)
    return data.T


def test_full_mix_equals_sum_of_stems_with_gain_undone(song):
    res = export.export(song, "test-model", kind="mix", mixer={}, fmt="wav")
    out = _read(library.song_dir(song) / "exports" / res["files"][0])
    total = sum(_read(library.stem_file(song, "test-model", s)) for s in ["bass", "drums", "other", "vocals"])
    np.testing.assert_allclose(out, total * 10 ** (2 / 20), atol=1e-4)
    assert res["files"] == ["My Song - mix.wav"]


def test_stems_export_with_range_and_zip(song):
    res = export.export(song, "test-model", kind="stems", stems=["bass", "drums"], fmt="flac", start=0.5, end=1.5)
    assert res["files"] == ["My Song - bass (0m00.5s-0m01.5s).flac", "My Song - drums (0m00.5s-0m01.5s).flac"]
    assert res["download"].endswith(".zip")
    data, sr = sf.read(str(library.song_dir(song) / "exports" / res["files"][0]))
    assert len(data) == pytest.approx(sr * 1.0, abs=2)


def test_loud_mix_is_turned_down_not_clipped(song):
    mixer = {"master_db": 24}
    res = export.export(song, "test-model", kind="mix", mixer=mixer)
    out = _read(library.song_dir(song) / "exports" / res["files"][0])
    assert np.abs(out).max() <= 0.9991
    assert res["note"]


def test_bad_requests(song):
    with pytest.raises(ValueError):
        export.export(song, "test-model", kind="mix", fmt="mp3")
    with pytest.raises(KeyError):
        export.export(song, "nope", kind="mix")
    with pytest.raises(KeyError):
        export.export_path(song, "../project.json")
