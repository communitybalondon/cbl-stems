"""Jiang et al., "Large-Vocabulary Chord Transcription via Chord Structure Decomposition" (ISMIR 2019).

From https://github.com/music-x-lab/ISMIR2019-Large-Vocabulary-Chord-Recognition (MIT, see
LICENSE next to this file), commit 481f4ce:
- the network (CNNFeatureExtractor and ChordNet from chordnet_ismir_naive.py), inference
  only: the training helpers (data storage, pitch-shift augmentation, re-weighted loss,
  the mir framework's NetworkBehavior) are left out. Layer names are unchanged, so the
  published weights load as they are;
- the CQT input (CQTV2 in extractors/cqt.py) and the chord HMM's observation scores
  (XHMMDecoder.get_chord_tag_obs in extractors/xhmm_ismir.py). The decoding itself is done
  by cbl_stems.chord_engines on the song's beat grid.
"""
# ruff: noqa: E501
from __future__ import annotations

from pathlib import Path

import librosa
import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

from .complex_chord import NUM_TO_ABS_SCALE, Chord, ChordTypeLimit, shift_complex_chord_array

SR = 22050
HOP = 512
SHIFT_HIGH = 6
SHIFT_STEP = 3
SPEC_DIM = 252

chord_limit = ChordTypeLimit(
    triad_limit=6,
    seventh_limit=3,
    ninth_limit=3,
    eleventh_limit=2,
    thirteenth_limit=2,
)


def cqt(mono: np.ndarray) -> np.ndarray:
    """CQTV2: 288 bins, 3 per semitone from F#0, hop 512 at 22050 Hz. (frames, 288)."""
    result = librosa.hybrid_cqt(mono, sr=SR, bins_per_octave=36, fmin=librosa.note_to_hz("F#0"),
                                n_bins=288, tuning=None, hop_length=HOP).T
    return np.abs(result).astype(np.float32)


class CNNFeatureExtractor(nn.Module):

    def norm_layer(self, channels):
        return nn.InstanceNorm2d(channels)

    def __init__(self):
        super().__init__()
        self.cdim1 = 16
        self.cdim2 = 32
        self.cdim3 = 64
        self.cdim4 = 80
        self.conv1a = nn.Conv2d(1, self.cdim1, (3, 3), padding=(1, 1))
        self.norm1a = self.norm_layer(self.cdim1)
        self.conv1b = nn.Conv2d(self.cdim1, self.cdim1, (3, 3), padding=(1, 1))
        self.norm1b = self.norm_layer(self.cdim1)
        self.conv1c = nn.Conv2d(self.cdim1, self.cdim1, (3, 3), padding=(1, 1))
        self.norm1c = self.norm_layer(self.cdim1)
        self.pool1 = nn.MaxPool2d((1, 3))
        self.conv2a = nn.Conv2d(self.cdim1, self.cdim2, (3, 3), padding=(1, 1))
        self.norm2a = self.norm_layer(self.cdim2)
        self.conv2b = nn.Conv2d(self.cdim2, self.cdim2, (3, 3), padding=(1, 1))
        self.norm2b = self.norm_layer(self.cdim2)
        self.conv2c = nn.Conv2d(self.cdim2, self.cdim2, (3, 3), padding=(1, 1))
        self.norm2c = self.norm_layer(self.cdim2)
        self.pool2 = nn.MaxPool2d((1, 3))
        self.conv3a = nn.Conv2d(self.cdim2, self.cdim3, (3, 3), padding=(1, 1))
        self.norm3a = self.norm_layer(self.cdim3)
        self.conv3b = nn.Conv2d(self.cdim3, self.cdim3, (3, 3), padding=(1, 1))
        self.norm3b = self.norm_layer(self.cdim3)
        self.pool3 = nn.MaxPool2d((1, 4))
        self.conv4a = nn.Conv2d(self.cdim3, self.cdim4, (3, 3), padding=(1, 0))
        self.norm4a = self.norm_layer(self.cdim4)
        self.conv4b = nn.Conv2d(self.cdim4, self.cdim4, (3, 3), padding=(1, 0))
        self.norm4b = self.norm_layer(self.cdim4)
        self.output_size = 3 * self.cdim4

    def forward(self, x):
        batch_size = x.shape[0]
        seq_length = x.shape[1]
        x = x.view((batch_size, 1, seq_length, SPEC_DIM))
        x = F.selu(self.norm1a(self.conv1a(x)))
        x = F.selu(self.norm1b(self.conv1b(x)))
        x = F.selu(self.norm1c(self.conv1c(x)))
        x = self.pool1(x)
        x = F.selu(self.norm2a(self.conv2a(x)))
        x = F.selu(self.norm2b(self.conv2b(x)))
        x = F.selu(self.norm2c(self.conv2c(x)))
        x = self.pool2(x)
        x = F.selu(self.norm3a(self.conv3a(x)))
        x = F.selu(self.norm3b(self.conv3b(x)))
        x = self.pool3(x)
        x = F.selu(self.norm4a(self.conv4a(x)))
        x = F.selu(self.norm4b(self.conv4b(x)))
        x = x.transpose(1, 2).contiguous().view((batch_size, seq_length, self.output_size))
        return x


class ChordNet(nn.Module):

    def __init__(self):
        super().__init__()
        self.audio_feature_block = CNNFeatureExtractor()
        # Unused at inference, but part of the published weights.
        self.condition_linear = nn.Linear(self.audio_feature_block.output_size + 12 + chord_limit.triad_limit + 12, 128)
        self.hidden_dim1 = 192
        self.lstm1 = nn.LSTM(input_size=self.audio_feature_block.output_size, hidden_size=self.hidden_dim1 // 2,
                             num_layers=1, bidirectional=True, batch_first=True)
        self.output_dim1 = chord_limit.triad_limit * 12 + 2 + 12
        self.output_dim2 = (chord_limit.seventh_limit + chord_limit.ninth_limit + chord_limit.eleventh_limit
                            + chord_limit.thirteenth_limit + 4)
        self.final_fc1 = nn.Linear(self.hidden_dim1, self.output_dim1 + self.output_dim2)

    def forward(self, x):
        batch_size = x.shape[0]
        seq_length = x.shape[1]
        x = self.audio_feature_block(x)
        h = torch.zeros(2, batch_size, self.hidden_dim1 // 2, device=x.device)
        x1 = self.lstm1(x, (h, h.clone()))[0]
        x1 = self.final_fc1(x1).reshape((batch_size * seq_length, self.output_dim1 + self.output_dim2))
        bass_del = chord_limit.bass_slice_begin + 12 + 1
        seventh_del = bass_del + chord_limit.seventh_limit + 1
        ninth_del = seventh_del + chord_limit.ninth_limit + 1
        eleventh_del = ninth_del + chord_limit.eleventh_limit + 1
        thirteenth_del = eleventh_del + chord_limit.thirteenth_limit + 1
        return (x1[:, :chord_limit.bass_slice_begin], x1[:, chord_limit.bass_slice_begin:bass_del],
                x1[:, bass_del:seventh_del], x1[:, seventh_del:ninth_del], x1[:, ninth_del:eleventh_del],
                x1[:, eleventh_del:thirteenth_del])

    @torch.no_grad()
    def inference(self, spec: torch.Tensor) -> list[np.ndarray]:
        """spec: (frames, 288) CQT. Returns the six probability tables (triad, bass, 7, 9, 11, 13)."""
        n = spec.shape[0]
        out = self(spec[:, SHIFT_HIGH * SHIFT_STEP:SHIFT_HIGH * SHIFT_STEP + SPEC_DIM].reshape((1, n, SPEC_DIM)))
        return [F.softmax(o, dim=1).cpu().numpy() for o in out]


# --- the chord vocabulary and per-frame scores (from XHMMDecoder) ---------------------------
CHORD_LIST = Path(__file__).with_name("submission_chord_list.txt")


def known_chords(template_file: Path = CHORD_LIST) -> list[tuple[tuple, str]]:
    """Every chord of the list in all 12 keys, as (structure array, Harte name); 'N' first."""
    pool: dict[tuple, str] = {}
    for chord_name in template_file.read_text().splitlines():
        chord_name = chord_name.strip()
        if ":" not in chord_name:
            continue
        tokens = chord_name.split(":")
        array = Chord(chord_name).to_numpy()
        if -2 in array:
            continue
        for shift in range(12):
            shift_array = tuple(shift_complex_chord_array(array, shift))
            if shift_array not in pool:
                pool[shift_array] = f"{NUM_TO_ABS_SCALE[shift]}:{tokens[1]}"
    return [((0, -1, -1, -1, -1, -1), "N")] + list(pool.items())


def chord_log_probs(prob_list: list[np.ndarray], chords: list[tuple[tuple, str]]) -> tuple[list[str], np.ndarray]:
    """XHMMDecoder.get_chord_tag_obs (bass, 7th and extensions all used): (names, (frames, chords))."""
    prob_triad, prob_bass, *suffix_probs = prob_list
    names, arrays = [], []
    for array, name in chords:
        if all(array[i] < prob_list[i].shape[-1] for i in range(6)):
            names.append(name)
            arrays.append(list(array))
    arr = np.array(arrays, dtype=int)
    arr[:, 1] += 1  # bass adjust
    tiny = 1e-12
    logprob = np.log(prob_triad[:, arr[:, 0]] + tiny)
    has_bass = arr[:, 1] >= 0
    logprob[:, has_bass] += np.log(prob_bass[:, arr[has_bass, 1]] + tiny)
    for i in range(4):
        has = arr[:, i + 2] >= 0
        logprob[:, has] += np.log(suffix_probs[i][:, arr[has, i + 2]] + tiny)
    return names, logprob
