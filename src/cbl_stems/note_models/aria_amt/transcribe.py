"""Audio in, piano notes out: 30 s are heard at a time, in steps of 10 s, and each step writes down
the 10 s after the ones already written (they're its prompt)."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

import numpy as np
import torch

from .model import MAX_TOKENS, AriaAmt

SAMPLE_RATE = 16000
HOP = 160
WINDOW_MS, STEP_MS = 30000, 10000
LONGEST_NOTE_MS = 5000
DEFAULT_VELOCITY = 60

BOS, EOS, PAD = "<S>", "<E>", "<P>"
VELOCITIES = list(range(0, 126, 5))
VOCABULARY = [BOS, EOS, PAD, "<U>", "<D>",
              *(("prev", i) for i in range(128)), *(("on", i) for i in range(128)), *(("off", i) for i in range(128)),
              ("pedal", 0), ("pedal", 1), ("prev", "pedal"),
              *(("vel", v) for v in VELOCITIES), *(("onset", 10 * i) for i in range(3001))]
IDS = {t: i for i, t in enumerate(VOCABULARY)}
PEDAL_OFF, FIRST_TIME_OR_VELOCITY = IDS[("pedal", 0)], IDS[("vel", 0)]
STOP_AT = IDS[("onset", 2 * STEP_MS)]          # times from here on belong to the next step


def load(checkpoint: Path, device) -> AriaAmt:
    from safetensors.torch import load_file

    state = {k.removeprefix("_orig_mod."): v.float() for k, v in load_file(str(checkpoint)).items()}
    # (the inference code keeps query, key and value of the self-attention in one matrix)
    for k in [k for k in state if k.endswith("combined_qkv.weight")]:
        for name, part in zip(("query", "key", "value"), state.pop(k).chunk(3)):
            state[k.replace("combined_qkv", name)] = part
    model = AriaAmt()
    model.load_state_dict(state)
    return model.to(device).eval()


# --- what the model hears ------------------------------------------------------------------------
class LogMel:
    """384 mel bands from a long window and 128 from a short one, as in Aria-AMT."""

    def __init__(self, device):
        from ..transkun.Util import melscale_fbanks

        self.parts = [(n, torch.hann_window(n, device=device),
                       melscale_fbanks(n_freqs=n // 2 + 1, f_min=30, f_max=top, n_mels=mels,
                                       sample_rate=SAMPLE_RATE).to(device))
                      for n, mels, top in ((2048, 384, 8000), (800, 128, 4000))]

    def __call__(self, audio: torch.Tensor) -> torch.Tensor:
        mels = []
        for n, window, filters in self.parts:
            power = torch.stft(audio, n, HOP, window=window, return_complex=True).abs() ** 2
            mels.append((power[..., :-1].transpose(1, 2) @ filters).transpose(1, 2))
        log = torch.clamp(torch.cat(mels, 1), min=1e-10).log10()
        log = torch.maximum(log, log.amax(dim=(1, 2), keepdim=True) - 8.0)
        return (log + 4.0) / 4.0


# --- writing tokens ---------------------------------------------------------------------------------
def _settle(scores: torch.Tensor, best: int) -> int:
    """Times and velocities: the average of the choices within two steps of the best one."""
    p = torch.softmax(scores, -1)
    low, high = max(best - 2, FIRST_TIME_OR_VELOCITY), min(best + 2, len(VOCABULARY) - 1)
    if best < FIRST_TIME_OR_VELOCITY:
        idx = torch.tensor([best, *range(low, high + 1)] if low <= high else [best])
    else:
        idx = torch.arange(low, high + 1)
    p = p[idx]
    return int(((p * idx).sum() / (p.sum() + 1e-9)).round())


@torch.inference_mode()
def write(model: AriaAmt, mel: torch.Tensor, prompt: list, should_stop: Callable[[], None] | None = None) -> list:
    """The tokens for one 30 s stretch: the prompt, then what the model hears in its first 20 s."""
    state = model.decoder.start(model.encoder(mel))
    ids = [IDS[t] for t in prompt]
    new, at = ids, 0
    while len(ids) < MAX_TOKENS - 1:
        scores = model.decoder(torch.tensor([new], device=mel.device), state, at)[0].float().cpu()
        scores[PEDAL_OFF] *= 1.05                       # (the original favours letting the pedal go)
        token = _settle(scores, int(scores.argmax()))
        if token == IDS[EOS]:
            return [VOCABULARY[i] for i in ids] + [EOS]
        if token >= STOP_AT:                            # its time is past the first 20 s: drop that note
            return [VOCABULARY[i] for i in ids[:-1]]
        at, new = len(ids), [token]
        ids.append(token)
        if should_stop and len(ids) % 50 == 0:
            should_stop()
    return [VOCABULARY[i] for i in ids]


# --- tokens <-> notes ---------------------------------------------------------------------------------
def to_notes(tokens: list, length_ms: int) -> tuple[list[list[int]], list[tuple[int, int]], list[int]]:
    """([[start, end, pitch, velocity] in ms], [(time, pedal 0/1)], notes still held at the end)."""
    for stop in (EOS, PAD):
        if stop in tokens:
            tokens = tokens[:tokens.index(stop)]
    first = tokens.index(BOS) if BOS in tokens else len(tokens)
    held: dict[int, tuple[int, int]] = {}
    pedal: list[tuple[int, int]] = []
    notes: list[list[int]] = []
    for kind, value in tokens[:first]:
        if kind != "prev":
            raise ValueError("The prompt has something other than held notes in it.")
        if value == "pedal":
            pedal.append((0, 1))
        else:
            held[value] = (0, DEFAULT_VELOCITY)
    rest = tokens[first + 1:]
    padded = [*rest[2:], (None, None)]
    for (kind, value), (kind2, value2), (kind3, value3) in zip(rest, rest[1:], padded):
        if kind == "prev":
            raise ValueError("A held note came after the start.")
        if kind == "pedal":
            pedal.append((value2, value))
        elif kind == "on":
            if (kind2, kind3) != ("onset", "vel"):
                raise ValueError("A note without its time and velocity.")
            held[value] = (value2, value3)
        elif kind == "off":
            if kind2 != "onset":
                raise ValueError("A note's end without its time.")
            if value in held:
                start, velocity = held.pop(value)
                notes.append([start, min(value2, start + LONGEST_NOTE_MS), value, velocity])
    for pitch, (start, velocity) in held.items():
        notes.append([start, min(length_ms, start + LONGEST_NOTE_MS), pitch, velocity])
    return sorted(notes, key=lambda n: n[0]), pedal, list(held)


def resolve_overlaps(notes: list[list[int]]) -> list[list[int]]:
    """The same key twice at once: one note per start, cut where the next one starts."""
    by_pitch: dict[int, list[list[int]]] = {}
    for n in notes:
        by_pitch.setdefault(n[2], []).append(n)
    keep = []
    for same in by_pitch.values():
        same.sort(key=lambda n: (n[0], n[1]))
        single: list[list[int]] = []
        for n in same:
            if single and single[-1][0] == n[0]:
                last = single[-1]
                if n[1] > last[1]:
                    last[1], last[3] = n[1], n[3]
                elif n[1] == last[1]:
                    last[3] = max(last[3], n[3])
                continue
            single.append(n)
        for a, b in zip(single, single[1:]):
            a[1] = min(a[1], b[0])
        keep += single
    ids = {id(n) for n in keep if n[1] > n[0]}
    return [n for n in notes if id(n) in ids]


def _pedal_times(pedal: list[tuple[int, int]], end: int) -> list[tuple[int, int]]:
    out, down = [], None
    for t, on in sorted(pedal, key=lambda p: p[0]):
        if on and down is None:
            down = t
        elif not on and down is not None:
            out.append((down, t))
            down = None
    if down is not None:
        out.append((down, end))
    return out


def _nearest(value: int, step: int, most: int) -> int:
    """The closest multiple of `step` in 0..most; halfway goes the way the original's search does."""
    low, high, closest = 0, most // step, 0
    while low <= high:
        mid = (low + high) // 2
        if abs(mid * step - value) < abs(closest - value):
            closest = mid * step
        if mid * step < value:
            low = mid + 1
        else:
            high = mid - 1
    return closest


def prompt_from(tokens: list, start: int = STEP_MS, end: int = 2 * STEP_MS - 1) -> list:
    """The part between start and end (ms), as the next step's prompt: what's held then, and the notes since."""
    notes, pedal, _ = to_notes(tokens, WINDOW_MS)
    if not notes:
        return [BOS]
    downs = _pedal_times(pedal, notes[-1][1])
    for n in notes:                               # notes ring on while the pedal is down
        n[1] = next((b for a, b in downs if a < n[1] < b), n[1])
    notes = resolve_overlaps(notes)
    if not notes:
        return [BOS]
    downs = _pedal_times(pedal, notes[-1][1])
    held, events = [], []
    for a, b, pitch, velocity in notes:
        if b <= start or a >= end:
            continue
        qa, qb = _nearest(a - start, 10, WINDOW_MS), _nearest(b - start, 10, WINDOW_MS)
        qv = _nearest(velocity, 5, 125) or (5 if velocity else 0)
        if a < start and pitch not in held:
            held.append(pitch)
        else:
            if qa == qb or ("on", pitch, qa, qv) in events:
                continue
            events.append(("on", pitch, qa, qv))
        if b < end:
            events.append(("off", pitch, qb, None))
    pedals = []
    for a, b in downs:
        if b <= start or a >= end:
            continue
        if a < start <= b:
            held.append("pedal")
        else:
            pedals.append(("pedal", 1, _nearest(a - start, 10, WINDOW_MS), None))
        if b < end:
            pedals.append(("pedal", 0, _nearest(b - start, 10, WINDOW_MS), None))
    events = sorted(events + pedals, key=lambda e: (e[2], {"pedal": 0, "off": 1, "on": 2}[e[0]]))
    out = [("prev", p) for p in held] + [BOS]
    for kind, value, t, velocity in events:
        out += [(kind, value), ("onset", t)] + ([("vel", velocity)] if kind == "on" else [])
    return out


# --- silence: a seq-to-seq model invents notes there ---------------------------------------------------
def silences(audio: np.ndarray) -> list[tuple[int, int]]:
    """Stretches of 5 s or more that are 45 dB under the loudest moment, in ms."""
    import librosa

    size, hop = 2048, 512
    rms = librosa.feature.rms(y=audio, frame_length=size, hop_length=hop)[0]
    loud = librosa.amplitude_to_db(rms, ref=np.max, top_db=None) > -45
    edges = np.diff(np.concatenate(([True], loud, [True])).astype(int))
    starts, ends = np.where(edges == -1)[0], np.where(edges == 1)[0]
    ms = int(hop * 1e3 / SAMPLE_RATE)
    shortest = (SAMPLE_RATE // hop) * 5 + 1
    return [(int(a * ms), int((b - 1) * ms)) for a, b in zip(starts, ends) if b - a > shortest]


def without_silence(tokens: list, quiet: list[tuple[int, int]]) -> list:
    """Drop the notes that start in silence, and end the ones that ring into it."""
    if not quiet:
        return tokens

    def moved(t: int) -> int:
        return next((a for a, b in quiet if a <= t <= b), t)

    out: list = []
    sounding: set = set()
    for one, two, three in zip(tokens, [*tokens[1:], PAD], [*tokens[2:], PAD, PAD]):
        if not isinstance(one, tuple):
            out.append(one)
            continue
        kind, value = one
        if kind == "prev":
            out.append(one)
            sounding.add(value)
            continue
        if kind in ("onset", "vel"):
            continue
        on = kind == "on" or (kind == "pedal" and value == 1)
        what = "pedal" if kind == "pedal" else value
        if not isinstance(two, tuple):
            continue
        if on:
            if (what != "pedal" and not isinstance(three, tuple)) or what in sounding or moved(two[1]) != two[1]:
                continue
            sounding.add(what)
            out += [one, two] + ([three] if what != "pedal" else [])
        elif what in sounding:
            out += [one, ("onset", _nearest(moved(two[1]), 10, WINDOW_MS))]
            sounding.discard(what)
    return out


# --- a whole recording ------------------------------------------------------------------------------------
def join_steps(windows: int, step: Callable[[int, list], list], quiet: Callable[[int], list]) -> list:
    """Write one 30 s window after another. step(k, prompt) gives window k's tokens."""
    tokens, everything = [BOS], [BOS]
    for k in range(windows):
        prompt = tokens
        tokens = step(k, prompt)
        cleaned = without_silence(tokens, quiet(k))
        if len(cleaned) < len(tokens) - 15:            # only when a fair amount was invented
            tokens = cleaned
        try:
            following = prompt_from(tokens)
        except (ValueError, TypeError):                 # nonsense: leave this stretch out, carry on
            try:                                        # with what was held where this one started
                tokens = prompt_from(prompt, STEP_MS - 2, STEP_MS - 1)
            except (ValueError, TypeError):
                tokens = [BOS]
            continue
        if tokens[-1] == EOS:
            tokens = tokens[:-1]
        everything += [("onset", t[1] + k * STEP_MS) if isinstance(t, tuple) and t[0] == "onset" else t
                       for t in tokens[len(prompt):]]
        tokens = following
    return everything


def transcribe(model: AriaAmt, audio: np.ndarray, device, progress: Callable[[float], None] | None = None,
               should_stop: Callable[[], None] | None = None) -> list[list[float]]:
    """audio: mono, 16 kHz. Returns [[start, end, pitch, velocity 0..1], ...]."""
    step = SAMPLE_RATE * STEP_MS // 1000
    steps = max(3, -(-len(audio) // step))
    audio = np.concatenate([audio, np.zeros((steps + 1) * step - len(audio), np.float32)]).astype(np.float32)
    windows = steps - 1                                 # the last one writes the last 10 s
    mel = LogMel(device)

    def window(k: int) -> np.ndarray:
        return audio[k * step:(k + 3) * step]

    def one(k: int, prompt: list) -> list:
        if should_stop:
            should_stop()
        tokens = write(model, mel(torch.from_numpy(window(k))[None].to(device)), prompt, should_stop)
        if progress:
            progress((k + 1) / windows)
        return tokens

    tokens = join_steps(windows, one, lambda k: silences(window(k)))
    times = [t[1] for t in tokens if isinstance(t, tuple) and t[0] == "onset"]
    if not times:
        return []
    notes = resolve_overlaps(to_notes(tokens, times[-1])[0])
    return [[a / 1000, b / 1000, pitch, min(1.0, velocity / 127)] for a, b, pitch, velocity in notes]
