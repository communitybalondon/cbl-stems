"""Aria-AMT, seq-to-seq piano transcription (Louis Bradshaw, EleutherAI; code Apache 2.0, see
LICENSE; commit a1ab73f). Weights: piano-medium-double-1.0 on Hugging Face (loubb/aria-midi,
CC BY-NC-SA 4.0).

Rewritten from amt/inference/model.py, amt/inference/transcribe.py, amt/tokenizer.py and the
parts of EleutherAI's aria-utils (Apache 2.0) they use, because the original only runs on NVIDIA
cards and needs torchaudio. Changes: one song at a time on any device, a cache that only grows as
far as it's used, no random order of the held notes in a prompt, and the end of recordings
shorter than 30 s is transcribed too. tests/test_note_engines.py checks the joining of chunks;
the network and the token handling were compared with the original code when this was written.

Note lengths include the sustain pedal: that's how the model was trained.
"""
