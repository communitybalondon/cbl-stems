"""MuScriptor (Kyutai x Mirelo; code MIT, see LICENSE; weights CC BY-NC 4.0), version 0.4.0
from PyPI: the transcription parts only.

Copied: transcription_model.py (plus a lean way to load the large model, _load_lean), events.py, accelerator.py, models/, modules/, tokenizer/,
utils/{sampling,resample,audio,download,midi}.py, with imports made local. Left out: the
command line and web app (main.py, server.py, web_dist), sheet-music export (MuseScore),
audio rendering (soundfonts, auralization). utils/beats.py is copied for its helpers, but
its tempo detection (detect_beats) is never called: it needs the beat-this package, which
needs torchaudio; we have our own beat grid. The weights come from
Hugging Face (gated: accept the licence there and log in once, `uvx hf auth login`).
"""
