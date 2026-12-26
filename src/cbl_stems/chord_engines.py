"""Chord finders ("engines"), all run on the song's beat grid. The song view lets you pick one.

- "jiang": Jiang et al. 2019, a trained model (5 networks averaged) with a large chord
  vocabulary: sus2/sus4, 7ths, 9ths, dim, aug and slash chords (inversions, G/B).
- "btc":   BTC (Park et al. 2019), a trained transformer: major/minor, 6, 7ths, sus2/sus4,
  dim, aug (no slash chords).
- "v1":    the first, untrained finder (chord shapes on the separated stems, chords.py).
- "v1notes": the same plus the piano and bass notes (from the piano roll) as evidence.

The trained models listen to the full mix (what they were trained on), mono at 22050 Hz.
Their per-frame chord scores are smoothed with a Viterbi pass whose changes are only allowed
on beats, cheapest on beat 1, then mid-bar, dearest on the other beats (Jiang's own decoder,
fed with the song's beats and bars), so chords change on the beat instead of a little early.

The trained weights (BTC 12 MB, Jiang 5 x 5.7 MB) come from the authors' GitHub repositories
(MIT) the first time they're needed, pinned to a commit and checked against fixed SHA-256s.
"""

from __future__ import annotations

import time
import urllib.parse
from pathlib import Path
from typing import Callable

import numpy as np

from . import downloads, paths
from .chords import FLAT_KEYS, FLAT_NAMES, SHARP_NAMES

SR = 22050
ENGINES = {
    "v1": "Original",
    "v1notes": "Original + notes",
    "jiang": "Jiang (large vocabulary)",
    "btc": "BTC",
}
# The default for newly analysed songs.
DEFAULT_ENGINE = "v1notes"   # the owner's choice, 26 Dec 2026 (before: "v1"); songs keep the one they have
TRAINED = ("jiang", "btc")

_BTC_REPO = "https://raw.githubusercontent.com/jayg996/BTC-ISMIR19/2682317be668032e6e4b269ded36adaa2ad57df0/"
_JIANG_REPO = ("https://raw.githubusercontent.com/music-x-lab/ISMIR2019-Large-Vocabulary-Chord-Recognition/"
               "481f4ce703f8822b99f4037e9104ba1760e21ea3/")
_JIANG_NAME = "joint_chord_net_ismir_naive_v1.0_reweight(0.0,10.0)_s%d.best.sdict"
WEIGHTS: dict[str, list[tuple[str, str, str]]] = {   # engine: [(file, url, sha256)]
    "btc": [("btc_model_large_voca.pt", _BTC_REPO + "test/btc_model_large_voca.pt",
             "1673d23f8f9a55ae7f9e8b80a51da616debb22675b8d8b67ea6ce0ef37b0ab51")],
    "jiang": [(_JIANG_NAME % i, _JIANG_REPO + "cache_data/" + urllib.parse.quote(_JIANG_NAME % i), sha)
              for i, sha in enumerate([
                  "921b42d5d1cf9ce1c0c0e45a74d409b8066e0acec46058ef74e24ee0fb540761",
                  "bcb75859e0efa256696cf5da396b320093317b9b1d9560c304f46c25fe1f8b17",
                  "acddf85c3fff29954c4877021177d72e2cba9f729ce80c1010f054c477bf3f61",
                  "65d81a3ab73435aaaade586981b4cabdf57b8953d76052703e6968c32ef8421c",
                  "5ff6b0ec85640e17a09a9b3de68c93fdd45adc24488e8fa9be5715c28d561122",
              ])],
}
WEIGHTS_MB = {"btc": 12, "jiang": 29}

# Viterbi penalties (log-probability per 23 ms frame, Jiang's values): a change on beat 1,
# mid-bar (beat 3 of 4), any other beat; between beats changes aren't allowed at all.
# Outside the beat grid (intro/outro with no beats) changes cost FREE_PENALTY.
PENALTY_DOWNBEAT, PENALTY_HALF_BAR, PENALTY_BEAT = 15.0, 45.0, 100.0
FREE_PENALTY = 30.0
JIANG_FRAME = 512 / SR
# BTC's scores are one log-probability per 93 ms frame (Jiang adds up six per 23 ms frame):
# 0.35 x the penalties gave about as many chords as Jiang and the most agreement with it
# (O Come All Ye Faithful 92%, Falai 79%; tried 0.05-1.0).
PENALTY_FACTOR = {"jiang": 1.0, "btc": 0.35}


# --- weights ---------------------------------------------------------------------------
def weights_dir() -> Path:
    return paths.models_dir() / "chords"


def ensure_weights(engine: str, log: Callable[[str], None] = print,
                   should_cancel: Callable[[], bool] | None = None) -> list[Path]:
    out = []
    for name, url, sha in WEIGHTS[engine]:
        path = weights_dir() / engine / name
        if not path.is_file():
            if not out:
                log(f"Downloading the {ENGINES[engine]} chord model (about {WEIGHTS_MB[engine]} MB, only once)")
            path.parent.mkdir(parents=True, exist_ok=True)
            downloads.download_url(url, path, progress=lambda *a: None, should_cancel=should_cancel)
        if downloads.sha256_of(path) != sha:
            path.unlink(missing_ok=True)
            raise RuntimeError(f"The {ENGINES[engine]} chord model didn't download correctly. Try again.")
        out.append(path)
    return out


# --- the models: audio -> per-frame chord log-probabilities ------------------------------
def jiang_scores(mono: np.ndarray, device, log: Callable[[str], None] = print,
                 should_cancel: Callable[[], bool] | None = None) -> tuple[list[str], np.ndarray, float]:
    import torch

    from .chord_models.jiang import chordnet

    files = ensure_weights("jiang", log, should_cancel)
    spec = torch.from_numpy(chordnet.cqt(mono)).to(device)
    probs = None
    for f in files:
        if should_cancel and should_cancel():
            raise downloads.Cancelled()
        net = chordnet.ChordNet()
        net.load_state_dict(torch.load(f, map_location="cpu", weights_only=True)["net"])
        out = net.to(device).eval().inference(spec)
        probs = out if probs is None else [p + o for p, o in zip(probs, out)]
    probs = [p / len(files) for p in probs]
    names, logprob = chordnet.chord_log_probs(probs, chordnet.known_chords())
    return names, logprob, JIANG_FRAME


BTC_CONFIG = {"feature_size": 144, "timestep": 108, "num_chords": 170, "input_dropout": 0.2,
              "layer_dropout": 0.2, "attention_dropout": 0.2, "relu_dropout": 0.2, "num_layers": 8,
              "num_heads": 4, "hidden_size": 128, "total_key_depth": 128, "total_value_depth": 128,
              "filter_size": 128, "loss": "ce", "probs_out": False}
BTC_HOP = 2048
_BTC_QUALITIES = ["min", "maj", "dim", "aug", "min6", "maj6", "min7", "minmaj7", "maj7", "7", "dim7",
                  "hdim7", "sus2", "sus4"]


def btc_labels() -> list[str]:
    roots = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
    return [f"{roots[i // 14]}:{_BTC_QUALITIES[i % 14]}" for i in range(168)] + ["N", "N"]  # X (unknown) -> N


def btc_scores(mono: np.ndarray, device, log: Callable[[str], None] = print,
               should_cancel: Callable[[], bool] | None = None) -> tuple[list[str], np.ndarray, float]:
    import librosa
    import torch

    from .chord_models.btc.model import BTC_model

    (path,) = ensure_weights("btc", log, should_cancel)
    allowed = [(np._core.multiarray.scalar, "numpy.core.multiarray.scalar"), np.dtype, np.dtypes.Float64DType]
    with torch.serialization.safe_globals(allowed):
        ckpt = torch.load(path, map_location="cpu", weights_only=True)
    model = BTC_model(config=BTC_CONFIG)
    model.load_state_dict(ckpt["model"])
    model = model.to(device).eval()
    feat = np.log(np.abs(librosa.cqt(mono, sr=SR, n_bins=144, bins_per_octave=24, hop_length=BTC_HOP)) + 1e-6).T
    feat = (feat - ckpt["mean"]) / ckpt["std"]
    n, steps = len(feat), BTC_CONFIG["timestep"]
    feat = np.pad(feat, ((0, (-n) % steps), (0, 0)))
    x = torch.tensor(feat, dtype=torch.float32, device=device).unsqueeze(0)
    out = []
    with torch.no_grad():
        for t in range(x.shape[1] // steps):
            h, _ = model.self_attn_layers(x[:, steps * t:steps * (t + 1)])
            out.append(torch.log_softmax(model.output_layer.output_projection(h), -1)[0].cpu().numpy())
    logprob = np.concatenate(out)[:n]
    return btc_labels(), logprob, BTC_HOP / SR


# --- decoding on the beat grid --------------------------------------------------------
def beat_frame_marks(n_frames: int, frame: float, beats, numbers, beats_per_bar: int) -> np.ndarray:
    """Per frame: 1 = free (outside the beats), 0 = no change, 2 = beat 1, 3 = mid-bar, 4 = other beat."""
    marks = np.ones(n_frames, dtype=np.int8)
    idx = [(int(round(b / frame)), int(nb)) for b, nb in zip(beats, numbers)]
    idx = [(i, nb) for i, nb in idx if 0 <= i < n_frames]
    if not idx:
        return marks
    for (a, _), (b, _) in zip(idx, idx[1:]):
        marks[a + 1:b] = 0
    half = beats_per_bar // 2 + 1 if beats_per_bar % 2 == 0 and beats_per_bar > 2 else None
    for i, nb in idx:
        marks[i] = 2 if nb == 1 else 3 if nb == half else 4
    return marks


def viterbi_on_beats(logprob: np.ndarray, marks: np.ndarray, scale: float = 1.0) -> np.ndarray:
    """Jiang's XHMMDecoder.decode (penalties times scale)."""
    cost = {1: FREE_PENALTY * scale, 2: PENALTY_DOWNBEAT * scale, 3: PENALTY_HALF_BAR * scale,
            4: PENALTY_BEAT * scale}
    n, k = logprob.shape
    dp = logprob[0].copy()
    back = np.zeros((n, k), dtype=np.int32)
    back[0] = np.arange(k)
    best = int(dp.argmax())
    same = np.arange(k)
    for t in range(1, n):
        if marks[t]:
            switch = dp[best] - cost[int(marks[t])]
            stay = dp >= switch
            back[t] = np.where(stay, same, best)
            dp = np.maximum(dp, switch) + logprob[t]
        else:
            back[t] = same
            dp = dp + logprob[t]
        best = int(dp.argmax())
    path = np.empty(n, dtype=np.int32)
    path[-1] = best
    for t in range(n - 1, 0, -1):
        path[t - 1] = back[t, path[t]]
    return path


def decode(names: list[str], logprob: np.ndarray, frame: float, beats, numbers, beats_per_bar: int,
           duration: float, scale: float = 1.0) -> list[tuple[float, float, str]]:
    marks = beat_frame_marks(len(logprob), frame, beats, numbers, beats_per_bar)
    path = viterbi_on_beats(logprob, marks, scale)
    beat_at = {int(round(b / frame)): float(b) for b in beats}
    segs: list[tuple[float, float, str]] = []
    start = 0
    for i in range(1, len(path) + 1):
        if i == len(path) or path[i] != path[start]:
            t0 = beat_at.get(start, start * frame)
            t1 = beat_at.get(i, min(i * frame, duration))
            name = names[path[start]]
            if segs and segs[-1][2] == name:
                segs[-1] = (segs[-1][0], t1, name)
            else:
                segs.append((t0, t1, name))
            start = i
    return segs


# --- names ----------------------------------------------------------------------------
_PC = {n: i for i, n in enumerate(SHARP_NAMES)} | {n: i for i, n in enumerate(FLAT_NAMES)} | {"Cb": 11, "Fb": 4}
QUALITY = {   # Harte quality -> how the app writes it
    "maj": "", "min": "m", "7": "7", "maj7": "maj7", "min7": "m7", "sus2": "sus2", "sus4": "sus4",
    "sus4(b7)": "7sus4", "dim": "dim", "aug": "aug", "dim7": "dim7", "hdim7": "m7b5", "maj6": "6",
    "min6": "m6", "minmaj7": "mMaj7", "9": "9", "maj9": "maj9", "min9": "m9", "11": "11", "13": "13",
}
INTERVAL = {"1": 0, "b2": 1, "2": 2, "b3": 3, "3": 4, "4": 5, "b5": 6, "5": 7, "#5": 8, "6": 9, "b7": 10, "7": 11,
            "9": 2}


def display(harte: str, key_name: str | None) -> dict:
    """'Eb:maj/3' in Eb major -> {'chord': 'Eb/G', 'root': 'Eb', 'quality': '', 'bass': 'G'}."""
    if harte in ("N", "X"):
        return {"chord": "N", "root": None, "quality": None, "bass": None}
    names = FLAT_NAMES if key_name in FLAT_KEYS else SHARP_NAMES
    root, _, rest = harte.partition(":")
    quality, _, bass = (rest or "maj").partition("/")
    pc = _PC[root]
    q = QUALITY.get(quality, quality)
    chord = names[pc] + q
    bass_name = names[pc]
    if bass and bass in INTERVAL and INTERVAL[bass] != 0:
        bass_name = names[(pc + INTERVAL[bass]) % 12]
        chord += f"/{bass_name}"
    return {"chord": chord, "root": names[pc], "quality": q, "bass": bass_name}


# --- one finder on one song -----------------------------------------------------------
def find(engine: str, mono: np.ndarray, beats, numbers, beats_per_bar: int, key_name: str | None, device,
         log: Callable[[str], None] = print, should_cancel: Callable[[], bool] | None = None) -> dict:
    """Chords from a trained model ('jiang' or 'btc'): {segments, method, source, seconds}."""
    t0 = time.perf_counter()
    scorer = {"jiang": jiang_scores, "btc": btc_scores}[engine]
    try:
        names, logprob, frame = scorer(mono, device, log, should_cancel)
    except (RuntimeError, NotImplementedError) as e:
        if getattr(device, "type", "cpu") == "cpu" or isinstance(e, downloads.Cancelled):
            raise
        import torch

        log(f"{ENGINES[engine]} on the CPU instead ({type(e).__name__} on {device.type})")
        names, logprob, frame = scorer(mono, torch.device("cpu"), log, should_cancel)
    duration = len(mono) / SR
    segments = []
    for start, end, harte in decode(names, logprob, frame, beats, numbers, beats_per_bar, duration,
                                    PENALTY_FACTOR[engine]):
        segments.append({"start": round(start, 3), "end": round(end, 3), **display(harte, key_name), "label": harte})
    return {
        "segments": segments,
        "engine": engine,
        "method": f"{ENGINES[engine]} chord model, changes on the beat grid",
        "source": "full mix",
        "seconds": round(time.perf_counter() - t0, 1),
    }
