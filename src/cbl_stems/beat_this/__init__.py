"""Beat This! beat and downbeat tracker (CPJKU, JKU Linz), MIT licence (see LICENSE).

Copied from https://github.com/CPJKU/beat_this at commit b95c8ab (v1.1.0):
only the model and the post-processing. The original package needs torchaudio,
just for its spectrogram; ours is in cbl_stems/beats.py, written with plain
PyTorch and checked against torchaudio's output (tests/test_beats.py).
"""
