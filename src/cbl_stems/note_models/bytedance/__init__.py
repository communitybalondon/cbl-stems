"""ByteDance's high-resolution piano transcription (Qiuqiang Kong et al., 2020; code MIT, see
LICENSE; weights CC BY 4.0, Zenodo record 4034264), from piano_transcription_inference 0.0.6.

Kept: the note model and its post-processing. Left out: the pedal model (notes end when the key
is let go, which is what the piano roll should show), and the torchlibrosa, matplotlib and wget
parts: the spectrogram and mel filters come from the checkpoint itself. The peak picking is
rewritten with numpy (the original loops over every frame of every key); tests compare both.
"""
