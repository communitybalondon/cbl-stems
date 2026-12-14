"""Basic Pitch (Spotify), Apache 2.0 licence (see LICENSE and NOTICE in this folder).

Copied from basic-pitch 0.4.0 (https://github.com/spotify/basic-pitch): the ONNX model
(saved_models/icassp_2022/nmp.onnx) and the parts of inference.py / note_creation.py that
turn audio into note events. The package itself can't be installed on Python 3.13 (it
needs an old TensorFlow), and we only need the ONNX model, which onnxruntime runs.
Changes: no TensorFlow/CoreML/pretty_midi/mir_eval imports; librosa helpers replaced by
the same formulas in numpy; a progress callback.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

import numpy as np
import scipy.signal

MODEL_PATH = Path(__file__).parent / "nmp.onnx"

# constants.py
FFT_HOP = 256
AUDIO_SAMPLE_RATE = 22050
AUDIO_WINDOW_LENGTH = 2
ANNOTATIONS_FPS = AUDIO_SAMPLE_RATE // FFT_HOP
ANNOT_N_FRAMES = ANNOTATIONS_FPS * AUDIO_WINDOW_LENGTH
AUDIO_N_SAMPLES = AUDIO_SAMPLE_RATE * AUDIO_WINDOW_LENGTH - FFT_HOP
MIDI_OFFSET = 21
MAX_FREQ_IDX = 87


# --- inference.py --------------------------------------------------------------------------
class Model:
    def __init__(self, model_path: Path = MODEL_PATH):
        import onnxruntime as ort

        self.session = ort.InferenceSession(str(model_path), providers=["CPUExecutionProvider"])

    def predict(self, x: np.ndarray) -> dict[str, np.ndarray]:
        out = self.session.run(
            ["StatefulPartitionedCall:1", "StatefulPartitionedCall:2", "StatefulPartitionedCall:0"],
            {"serving_default_input_2:0": x},
        )
        return dict(zip(["note", "onset", "contour"], out))


def _unwrap(output: np.ndarray, original_length: int, n_overlapping_frames: int) -> np.ndarray:
    n_olap = int(0.5 * n_overlapping_frames)
    if n_olap > 0:
        output = output[:, n_olap:-n_olap, :]
    n_frames = int(np.floor(original_length * (ANNOTATIONS_FPS / AUDIO_SAMPLE_RATE)))
    return output.reshape(output.shape[0] * output.shape[1], output.shape[2])[:n_frames, :]


def run_inference(audio: np.ndarray, model: Model, progress: Callable[[float], None] | None = None,
                  batch: int = 16) -> dict[str, np.ndarray]:
    """audio: mono float32 at 22 050 Hz. Returns frame-wise note/onset/contour activations."""
    n_overlapping_frames = 30
    overlap_len = n_overlapping_frames * FFT_HOP
    hop_size = AUDIO_N_SAMPLES - overlap_len
    original_length = audio.shape[0]
    audio = np.concatenate([np.zeros(overlap_len // 2, dtype=np.float32), audio.astype(np.float32)])
    windows = []
    for i in range(0, audio.shape[0], hop_size):
        w = audio[i: i + AUDIO_N_SAMPLES]
        if len(w) < AUDIO_N_SAMPLES:
            w = np.pad(w, (0, AUDIO_N_SAMPLES - len(w)))
        windows.append(w)
    outputs: dict[str, list] = {"note": [], "onset": [], "contour": []}
    for k in range(0, len(windows), batch):
        x = np.stack(windows[k: k + batch])[..., None].astype(np.float32)
        for name, v in model.predict(x).items():
            outputs[name].append(v)
        if progress:
            progress(min(1.0, (k + batch) / len(windows)))
    return {name: _unwrap(np.concatenate(v), original_length, n_overlapping_frames) for name, v in outputs.items()}


# --- note_creation.py ------------------------------------------------------------------------
def model_frames_to_time(n_frames: int) -> np.ndarray:
    original_times = np.arange(n_frames) * FFT_HOP / AUDIO_SAMPLE_RATE
    window_numbers = np.floor(np.arange(n_frames) / ANNOT_N_FRAMES)
    window_offset = (FFT_HOP / AUDIO_SAMPLE_RATE) * (ANNOT_N_FRAMES - (AUDIO_N_SAMPLES / FFT_HOP)) + 0.0018
    return original_times - (window_offset * window_numbers)


def _hz_to_midi(f: float) -> float:
    return 12 * (np.log2(f) - np.log2(440.0)) + 69


def constrain_frequency(onsets, frames, max_freq, min_freq):
    if max_freq is not None:
        idx = int(np.round(_hz_to_midi(max_freq) - MIDI_OFFSET))
        onsets[:, idx:] = 0
        frames[:, idx:] = 0
    if min_freq is not None:
        idx = int(np.round(_hz_to_midi(min_freq) - MIDI_OFFSET))
        onsets[:, :idx] = 0
        frames[:, :idx] = 0
    return onsets, frames


def get_infered_onsets(onsets, frames, n_diff: int = 2):
    diffs = []
    for n in range(1, n_diff + 1):
        frames_appended = np.concatenate([np.zeros((n, frames.shape[1])), frames])
        diffs.append(frames_appended[n:, :] - frames_appended[:-n, :])
    frame_diff = np.min(diffs, axis=0)
    frame_diff[frame_diff < 0] = 0
    frame_diff[:n_diff, :] = 0
    if np.max(frame_diff) > 0:
        frame_diff = np.max(onsets) * frame_diff / np.max(frame_diff)
    return np.max([onsets, frame_diff], axis=0)


def output_to_notes_polyphonic(frames, onsets, onset_thresh, frame_thresh, min_note_len, infer_onsets,
                               max_freq, min_freq, melodia_trick=True, energy_tol=11):
    """[(start_frame, end_frame, midi_pitch, amplitude)] (unchanged logic from Basic Pitch)."""
    n_frames = frames.shape[0]
    onsets, frames = constrain_frequency(onsets.copy(), frames.copy(), max_freq, min_freq)
    if infer_onsets:
        onsets = get_infered_onsets(onsets, frames)

    peak_thresh_mat = np.zeros(onsets.shape)
    peaks = scipy.signal.argrelmax(onsets, axis=0)
    peak_thresh_mat[peaks] = onsets[peaks]

    onset_idx = np.where(peak_thresh_mat >= onset_thresh)
    onset_time_idx = onset_idx[0][::-1]
    onset_freq_idx = onset_idx[1][::-1]

    remaining_energy = frames.copy()
    note_events = []
    for note_start_idx, freq_idx in zip(onset_time_idx, onset_freq_idx):
        if note_start_idx >= n_frames - 1:
            continue
        i = note_start_idx + 1
        k = 0
        while i < n_frames - 1 and k < energy_tol:
            if remaining_energy[i, freq_idx] < frame_thresh:
                k += 1
            else:
                k = 0
            i += 1
        i -= k
        if i - note_start_idx <= min_note_len:
            continue
        remaining_energy[note_start_idx:i, freq_idx] = 0
        if freq_idx < MAX_FREQ_IDX:
            remaining_energy[note_start_idx:i, freq_idx + 1] = 0
        if freq_idx > 0:
            remaining_energy[note_start_idx:i, freq_idx - 1] = 0
        amplitude = np.mean(frames[note_start_idx:i, freq_idx])
        note_events.append((note_start_idx, i, freq_idx + MIDI_OFFSET, amplitude))

    if melodia_trick:
        energy_shape = remaining_energy.shape
        while np.max(remaining_energy) > frame_thresh:
            i_mid, freq_idx = np.unravel_index(np.argmax(remaining_energy), energy_shape)
            remaining_energy[i_mid, freq_idx] = 0
            i = i_mid + 1
            k = 0
            while i < n_frames - 1 and k < energy_tol:
                if remaining_energy[i, freq_idx] < frame_thresh:
                    k += 1
                else:
                    k = 0
                remaining_energy[i, freq_idx] = 0
                if freq_idx < MAX_FREQ_IDX:
                    remaining_energy[i, freq_idx + 1] = 0
                if freq_idx > 0:
                    remaining_energy[i, freq_idx - 1] = 0
                i += 1
            i_end = i - 1 - k
            i = i_mid - 1
            k = 0
            while i > 0 and k < energy_tol:
                if remaining_energy[i, freq_idx] < frame_thresh:
                    k += 1
                else:
                    k = 0
                remaining_energy[i, freq_idx] = 0
                if freq_idx < MAX_FREQ_IDX:
                    remaining_energy[i, freq_idx + 1] = 0
                if freq_idx > 0:
                    remaining_energy[i, freq_idx - 1] = 0
                i -= 1
            i_start = i + 1 + k
            if i_end - i_start <= min_note_len:
                continue
            amplitude = np.mean(frames[i_start:i_end, freq_idx])
            note_events.append((i_start, i_end, freq_idx + MIDI_OFFSET, amplitude))
    return note_events
