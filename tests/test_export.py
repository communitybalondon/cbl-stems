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


def _peak_hz(x, sr=44100):
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    return np.argmax(spec) * sr / len(x)


def test_key_and_speed_change_in_export(home, tmp_path):
    import json

    from cbl_stems import library as lib
    from tests.conftest import SR

    src = tmp_path / "Tone.wav"
    t = np.arange(SR * 4) / SR
    tone = (0.3 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    sf.write(str(src), np.stack([tone, tone], 1), SR)
    slug = lib.import_file(src, "Tone.wav")
    run_dir = lib.song_dir(slug) / "stems" / "m"
    run_dir.mkdir(parents=True)
    for name in ("vocals", "bass"):
        sf.write(str(run_dir / f"{name}.flac"), np.stack([tone, tone], 1) * 0.5, SR, subtype="PCM_24")
    (run_dir / "run.json").write_text(json.dumps({"stems": ["vocals", "bass"], "sample_rate": SR, "gain_db": 0}))

    res = export.export(slug, "m", kind="stems", semitones=2, speed=0.8)
    assert res["files"][0] == "Tone - vocals (+2 st, 80%).wav"
    out, _ = sf.read(str(lib.song_dir(slug) / "exports" / res["files"][0]), always_2d=True)
    assert len(out) == pytest.approx(SR * 4 / 0.8, rel=0.01)                 # 80% speed = 25% longer
    assert _peak_hz(out[SR: 3 * SR, 0]) == pytest.approx(440 * 2 ** (2 / 12), rel=0.01)
    other, _ = sf.read(str(lib.song_dir(slug) / "exports" / res["files"][1]), always_2d=True)
    np.testing.assert_allclose(out, other, atol=1e-3)                        # stems still line up

    res = export.export(slug, "m", kind="mix", semitones=-3)
    out, _ = sf.read(str(lib.song_dir(slug) / "exports" / res["files"][0]), always_2d=True)
    assert _peak_hz(out[SR: 3 * SR, 0]) == pytest.approx(440 * 2 ** (-3 / 12), rel=0.01)
    with pytest.raises(ValueError):
        export.export(slug, "m", kind="mix", semitones=20)
