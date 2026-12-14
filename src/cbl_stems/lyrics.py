"""Lyrics with word timings, from the vocals stem (Whisper, run locally).

- `transcribe()` runs faster-whisper (the large-v3-turbo model by default) on the
  separated vocals, so the band doesn't confuse it. Every word gets a start and end time.
- `align()` takes lyrics pasted by the user (with their own line breaks and
  [Section] headings) and gives each word a time by lining it up with what
  Whisper heard. Whisper's spelling may be wrong; the pasted text is what's shown.

Results are saved in lyrics.json in the song folder.
"""

from __future__ import annotations

import difflib
import json
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import numpy as np

from . import audio_io, library, paths

DEFAULT_MODEL = "large-v3-turbo"
MODEL_SIZES_MB = {"large-v3-turbo": 1600, "large-v3": 3100, "medium": 1500, "small": 480, "base": 145, "tiny": 75}
SR = 16000  # what Whisper listens at


# --- the model ------------------------------------------------------------------------
def model_dir(name: str = DEFAULT_MODEL) -> Path:
    return paths.models_dir() / "whisper" / name


def ensure_model(name: str = DEFAULT_MODEL, log: Callable[[str], None] = print) -> Path:
    """Download the Whisper model into data/models/whisper/<name> the first time."""
    folder = model_dir(name)
    if (folder / "model.bin").is_file():
        return folder
    from faster_whisper.utils import download_model

    log(f"Downloading the lyrics model ({name}, about {MODEL_SIZES_MB.get(name, '?')} MB, only once)")
    folder.mkdir(parents=True, exist_ok=True)
    download_model(name, output_dir=str(folder))
    return folder


def _load_model(name: str, log: Callable[[str], None]):
    from faster_whisper import WhisperModel

    folder = ensure_model(name, log)
    # NVIDIA GPU if CTranslate2 can use it; otherwise the CPU (Macs: CTranslate2 has no Apple GPU support,
    # but int8 on the M-series CPU is quick: about a minute for a song).
    try:
        import ctranslate2

        if ctranslate2.get_cuda_device_count() > 0:
            return WhisperModel(str(folder), device="cuda", compute_type="float16"), "NVIDIA GPU"
    except Exception:  # noqa: BLE001
        pass
    return WhisperModel(str(folder), device="cpu", compute_type="int8"), "CPU"


# --- transcription ----------------------------------------------------------------------
def vocals_path(slug: str) -> Path:
    folder = library.song_dir(slug)
    summary = library.song_summary(folder)
    runs = [r for r in summary["runs"] if "vocals" in r["stems"]]
    full = [r for r in runs if not r["excerpt"]]
    run = next((r for r in full if r["name"] == summary["run"]), (full or runs or [None])[0])
    if not run:
        raise RuntimeError("Separate the song first: lyrics are taken from the vocals stem.")
    return library.stem_file(slug, run["name"], "vocals")


def transcribe(slug: str, language: str | None = None, model: str = DEFAULT_MODEL, *,
               progress: Callable[[float], None] | None = None,
               should_cancel: Callable[[], bool] | None = None,
               log: Callable[[str], None] = print) -> dict:
    audio = audio_io.load(vocals_path(slug), SR, 2).mean(axis=0).astype(np.float32)
    duration = len(audio) / SR
    whisper, device = _load_model(model, log)
    log(f"Listening to the vocals ({device})")
    segments, info = whisper.transcribe(
        audio, language=language or None, word_timestamps=True,
        vad_filter=True, vad_parameters={"min_silence_duration_ms": 500},
        condition_on_previous_text=False,        # songs repeat a lot; this avoids getting stuck in loops
        hallucination_silence_threshold=2.0,
        beam_size=5,
    )
    words, lines = [], []
    for seg in segments:  # a generator: the work happens while we loop
        if should_cancel and should_cancel():
            from .separate import Cancelled
            raise Cancelled()
        first = len(words)
        for w in seg.words or []:
            text = w.word.strip()
            if text:
                words.append({"text": text, "start": round(w.start, 3), "end": round(w.end, 3),
                              "p": round(w.probability, 2)})
        if len(words) > first:
            lines.append({"first": first, "last": len(words) - 1})
        if progress:
            progress(min(1.0, seg.end / max(duration, 1e-6)))
    result = {
        "version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "model": model,
        "device": device,
        "language": info.language,
        "words": words,
        "lines": lines,
    }
    old = read(slug) or {}
    if old.get("pasted_text"):
        result["pasted_text"] = old["pasted_text"]  # keep the user's lyrics
    write(slug, result)
    return result


# --- lyrics.json ---------------------------------------------------------------------------
def read(slug: str) -> dict | None:
    p = library.song_dir(slug) / "lyrics.json"
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def write(slug: str, data: dict) -> None:
    p = library.song_dir(slug) / "lyrics.json"
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


# --- lining up pasted lyrics with the sung words ------------------------------------------
_SECTION = re.compile(r"^\s*[\[(].*[\])]\s*$")   # [Refrão], (Verse 2), [Intro]


def normalise(word: str) -> str:
    """Lower case, no accents, no punctuation: 'Coração,' -> 'coracao'."""
    w = unicodedata.normalize("NFD", word.lower())
    w = "".join(c for c in w if unicodedata.category(c) != "Mn")
    return re.sub(r"[^\w]", "", w)


def parse_pasted(text: str) -> list[dict]:
    """Pasted lyrics -> [{type: section, text} | {type: line, words: [text]}] (blank lines kept as breaks)."""
    blocks: list[dict] = []
    for raw in text.replace("\r\n", "\n").split("\n"):
        line = raw.strip()
        if not line:
            if blocks and blocks[-1]["type"] != "break":
                blocks.append({"type": "break"})
        elif _SECTION.match(line):
            blocks.append({"type": "section", "text": line.strip("[]() ")})
        else:
            blocks.append({"type": "line", "words": line.split()})
    while blocks and blocks[-1]["type"] == "break":
        blocks.pop()
    return blocks


def align(pasted: list[dict], sung: list[dict]) -> list[dict]:
    """Give every pasted word a start/end time from the sung (Whisper) words.

    Matching is done on normalised words with difflib (longest matching runs first).
    Pasted words that weren't matched get times in between their matched neighbours.
    """
    flat = [(bi, wi, w) for bi, b in enumerate(pasted) if b["type"] == "line" for wi, w in enumerate(b["words"])]
    a = [normalise(w) for _, _, w in flat]
    b = [normalise(w["text"]) for w in sung]
    times: list[tuple[float, float] | None] = [None] * len(flat)
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    for block in sm.get_matching_blocks():
        for k in range(block.size):
            s = sung[block.b + k]
            times[block.a + k] = (s["start"], s["end"])
    # Fill the gaps: spread unmatched words evenly between the neighbours that matched.
    known = [i for i, t in enumerate(times) if t]
    if not known:
        return []
    for i in range(len(times)):
        if times[i]:
            continue
        prev = max((k for k in known if k < i), default=None)
        nxt = min((k for k in known if k > i), default=None)
        if prev is None:
            t = times[nxt][0] - 0.3 * (nxt - i)
        elif nxt is None:
            t = times[prev][1] + 0.3 * (i - prev)
        else:
            frac = (i - prev) / (nxt - prev)
            t = times[prev][1] + frac * (times[nxt][0] - times[prev][1])
        times[i] = (max(0.0, t), max(0.0, t) + 0.2)
    out = []
    for bi, blk in enumerate(pasted):
        if blk["type"] != "line":
            out.append(dict(blk))
            continue
        words = []
        for k, (bj, wi, w) in enumerate(flat):
            if bj == bi:
                words.append({"text": w, "start": round(times[k][0], 3), "end": round(times[k][1], 3),
                              "matched": k in known})
        out.append({"type": "line", "words": words})
    return out


MAX_LINE_WORDS = 9


def whisper_lines(lyr: dict) -> list[dict]:
    """Whisper's words as cifra lines: one per sung phrase.

    Whisper's own segments can be 20 seconds long, so they're split again at
    commas/full stops, at pauses, and when they get long.
    """
    words = lyr.get("words", [])
    blocks: list[dict] = []
    prev_end = None
    for ln in lyr.get("lines", []):
        ws = words[ln["first"]: ln["last"] + 1]
        if not ws:
            continue
        if prev_end is not None and ws[0]["start"] - prev_end > 4.0:
            blocks.append({"type": "break"})  # a long gap: new verse/section
        line: list[dict] = []
        for k, w in enumerate(ws):
            line.append(dict(w))
            nxt = ws[k + 1] if k + 1 < len(ws) else None
            pause = nxt is not None and nxt["start"] - w["end"] > 0.6
            punct = w["text"].rstrip()[-1:] in ",.;!?"
            # (very short lines like "Ó" or "Nos" read badly: they stay with their phrase)
            if nxt is None or ((pause or punct) and len(line) >= 3) or len(line) >= MAX_LINE_WORDS \
                    or (pause and nxt["start"] - w["end"] > 2.0):
                blocks.append({"type": "line", "words": line})
                line = []
        prev_end = ws[-1]["end"]
    # A single word on its own line (a long held "Nos..." before "rendemos a Jesus") joins the next line.
    merged: list[dict] = []
    for b in blocks:
        if merged and b["type"] == "line" and merged[-1]["type"] == "line" and len(merged[-1]["words"]) == 1 \
                and len(b["words"]) < MAX_LINE_WORDS:
            b = {"type": "line", "words": merged.pop()["words"] + b["words"]}
        merged.append(b)
    return merged


def heard_text(lyr: dict) -> str:
    """What Whisper heard, laid out in lines: the starting point for correcting the lyrics."""
    out = []
    for b in whisper_lines(lyr):
        if b["type"] == "break":
            out.append("")
        else:
            out.append(" ".join(w["text"] for w in b["words"]).rstrip(",;"))
    return "\n".join(out).strip()


def match_ratio(blocks: list[dict]) -> float | None:
    """Share of pasted words that were found in the singing (None when nothing was pasted)."""
    flags = [w.get("matched") for b in blocks if b["type"] == "line" for w in b["words"] if "matched" in w]
    return round(sum(flags) / len(flags), 2) if flags else None


# --- running in a separate process -------------------------------------------------------------
# faster-whisper (CTranslate2) and PyTorch each bring their own OpenMP library; on macOS,
# loading both in one process can crash. So the engine runs the transcription in a
# child process (no PyTorch there), which also gives the 1.6 GB model's memory back afterwards.

def transcribe_in_subprocess(slug: str, language: str | None, model: str = DEFAULT_MODEL, *,
                             progress: Callable[[float], None] | None = None,
                             should_cancel: Callable[[], bool] | None = None,
                             log: Callable[[str], None] = print) -> None:
    import os
    import subprocess
    import sys
    import threading

    cmd = [sys.executable, "-m", "cbl_stems.lyrics", slug, language or "", model]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                            env={**os.environ, "PYTHONUNBUFFERED": "1"}, **paths.no_window())
    stderr: list[str] = []
    threading.Thread(target=lambda: stderr.extend(proc.stderr), daemon=True).start()

    def watch_cancel():
        import time

        while proc.poll() is None:
            if should_cancel and should_cancel():
                proc.terminate()
                return
            time.sleep(0.2)

    threading.Thread(target=watch_cancel, daemon=True).start()
    for line in proc.stdout:
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        if "progress" in msg and progress:
            progress(float(msg["progress"]))
        if "log" in msg:
            log(msg["log"])
    proc.wait()
    if should_cancel and should_cancel():
        from .separate import Cancelled
        raise Cancelled()
    if proc.returncode != 0:
        tail = "".join(stderr[-15:]).strip().splitlines()
        raise RuntimeError(tail[-1] if tail else f"The lyrics process stopped (code {proc.returncode}).")


def _child_main(argv: list[str]) -> int:
    slug, language, model = argv[0], argv[1] or None, argv[2]

    def say(**msg):
        print(json.dumps(msg), flush=True)

    transcribe(slug, language, model, progress=lambda f: say(progress=round(f, 4)), log=lambda t: say(log=t))
    return 0


if __name__ == "__main__":
    import sys

    sys.exit(_child_main(sys.argv[1:]))
