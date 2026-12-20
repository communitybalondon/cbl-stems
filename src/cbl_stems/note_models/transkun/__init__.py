"""Transkun (Yujia Yan, MIT; see LICENSE), version 2.0.1 from PyPI: the inference parts only.

Copied: ModelTransformer.py, LayersTransformer.py, Util.py, Data.py, CRF/. Changes, marked
"cbl_stems": the mel filters are computed here instead of with torchaudio, pretty_midi is
imported only by the MIDI functions (not used here), and the scoring code (Evaluation.py,
mir_eval) is left out. The weights (2.0.pt, 56 MB) come from the same PyPI wheel on first use.
"""
