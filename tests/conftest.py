"""Shared test helpers: a temporary library with a fake separated song."""

import json

import numpy as np
import pytest
import soundfile as sf

SR = 44100
STEMS = ["bass", "drums", "other", "vocals"]


@pytest.fixture(autouse=True)
def basic_pitch_only(monkeypatch):
    """Tests find notes with Basic Pitch unless they say otherwise (the real defaults would
    download MuScriptor); test_note_engines checks the defaults themselves."""
    from cbl_stems import note_engines

    monkeypatch.setattr(note_engines, "STEM_DEFAULTS", {})


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("CBL_STEMS_HOME", str(tmp_path / "data"))
    return tmp_path / "data"


def write_wav(path, seconds=2.0, freq=220.0, amp=0.5):
    t = np.arange(int(SR * seconds)) / SR
    tone = (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)
    sf.write(str(path), np.stack([tone, tone * 0.5], axis=1), SR)
    return path


@pytest.fixture
def song(home, tmp_path):
    """An imported song with one run of 4 stems; the stems were turned down 2 dB."""
    from cbl_stems import library

    src = write_wav(tmp_path / "My Song.wav")
    slug = library.import_file(src, "My Song.wav")
    run_dir = library.song_dir(slug) / "stems" / "test-model"
    run_dir.mkdir(parents=True)
    rng = np.random.default_rng(1)
    for name in STEMS:
        audio = (rng.standard_normal((SR * 2, 2)) * 0.03).astype(np.float32)
        sf.write(str(run_dir / f"{name}.flac"), audio, SR, subtype="PCM_24")
    (run_dir / "run.json").write_text(json.dumps({
        "model_id": "test-model", "model_name": "Test model", "stems": STEMS,
        "sample_rate": SR, "gain_db": -2.0, "audio_seconds": 2.0, "finished_at": "2026-12-14T10:00:00+00:00",
    }))
    return slug
