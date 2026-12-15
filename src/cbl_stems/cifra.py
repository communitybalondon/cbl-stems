"""The cifra (chord chart): lyrics with each chord above the word where it changes.

build()       lyrics.json (words with times) + analysis.json (chords with times) -> cifra.json
render_text() plain text, chords on the line above (for WhatsApp, ProPresenter, email)
render_pdf()  an A4 PDF

cifra.json keeps the chords in the song's original key; transposing and capo are
applied when it's shown or exported. Edits made in the app are saved in cifra.json
("edited": true) and only a "Rebuild" replaces them.
"""

from __future__ import annotations

import io
import json
from datetime import datetime, timezone

from . import library, lyrics, music

CHORD_LEAD = 0.35         # a chord up to this much before a word still belongs on that word
PICKUP = 1.2              # a chord this close before a line goes on its first word, not in an interlude


def _chord_changes(analysis: dict) -> list[tuple[float, str]]:
    out: list[tuple[float, str]] = []
    for s in (analysis.get("chords") or {}).get("segments", []):
        if s["chord"] == "N":
            continue
        if out and out[-1][1] == s["chord"]:
            continue
        out.append((float(s["start"]), s["chord"]))
    return out


def _chord_at(changes: list[tuple[float, str]], t: float) -> str | None:
    current = None
    for start, name in changes:
        if start <= t + 1e-3:
            current = name
        else:
            break
    return current


# --- syllables: chords go above the syllable sung when they change ------------------------
_VOWELS = set("aeiouyáéíóúâêôãõàèìòùäëïöüAEIOUYÁÉÍÓÚÂÊÔÃÕÀÈÌÒÙÄËÏÖÜ")
_ONSET_PAIRS = {"lh", "nh", "ch", "qu", "gu", "br", "cr", "dr", "fr", "gr", "pr", "tr", "vr", "bl", "cl",
                "fl", "gl", "pl", "th", "sh", "ph", "wh"}


def syllable_starts(word: str) -> list[int]:
    """Rough start index of each syllable (Portuguese/English): 'acolhe' -> [0, 1, 3] (a|co|lhe)."""
    letters = [i for i, ch in enumerate(word) if ch.isalpha()]
    if not letters:
        return [0]
    starts = [letters[0]]
    i = letters[0]
    seen_vowel = False
    while i < len(word):
        if word[i] in _VOWELS:
            if seen_vowel and i > 0 and word[i - 1] not in _VOWELS:
                # a new vowel group after consonants: the syllable starts at the consonant(s) before it
                cut = i - 1
                if i >= 2 and word[i - 2:i].lower() in _ONSET_PAIRS and word[i - 3:i - 2] not in ("",) and cut - 1 > starts[-1]:
                    cut = i - 2
                if cut > starts[-1]:
                    starts.append(cut)
            seen_vowel = True
            while i + 1 < len(word) and word[i + 1] in _VOWELS:  # diphthongs stay together
                i += 1
        i += 1
    return starts


def syllable_times(word: dict, onsets) -> list[float]:
    """When each syllable of a word starts. Whisper only knows the word's start and end, so the
    syllable attacks heard in the vocals stem (onsets) are used where they fit; otherwise the
    word's time is shared out (the last syllable, usually the held one, gets a double share)."""
    import numpy as np

    n = len(syllable_starts(word["text"]))
    start, end = word["start"], max(word["end"], word["start"] + 1e-3)
    weights = [1.0] * n
    if n > 1 and end - start > 0.7:
        weights[-1] = 2.0
    total = sum(weights)
    expected = [start + (end - start) * sum(weights[:k]) / total for k in range(n)]
    if n == 1 or onsets is None or len(onsets) == 0:
        return [round(t, 3) for t in expected]
    times = [start]
    inside = [float(o) for o in onsets if start + 0.08 < o < end - 0.05]
    window = (end - start) / n * 0.6
    for k in range(1, n):
        cands = [o for o in inside if abs(o - expected[k]) <= window and o > times[-1] + 0.05]
        times.append(min(cands, key=lambda o: abs(o - expected[k])) if cands else max(expected[k], times[-1] + 0.05))
    return [round(t, 3) for t in times]


def _syllable_at(word: dict, t: float) -> int:
    """Index in the word's text of the syllable being sung at time t."""
    starts = syllable_starts(word["text"])
    if t <= word["start"] or len(starts) == 1:
        return starts[0]
    if word.get("syl") and len(word["syl"]) == len(starts):
        k = 0
        while k + 1 < len(starts) and t >= word["syl"][k + 1] - 0.1:  # a chord a touch early still counts
            k += 1
        return starts[k]
    dur = max(word["end"] - word["start"], 1e-3)
    weights = [1.0] * len(starts)
    if dur > 0.7:
        weights[-1] = 2.0  # the last syllable is usually the held one
    frac = min(1.0, (t - word["start"]) / dur) * sum(weights)
    acc = 0.0
    for k, w in enumerate(weights):
        acc += w
        if frac < acc - 1e-9:
            return starts[k]
    return starts[-1]


def chords_of(word: dict) -> list[dict]:
    """A word's chords as [{c: name, i: index in the text}] (older files had plain names)."""
    out = []
    for ch in word.get("chords", []) or []:
        out.append({"c": ch, "i": 0} if isinstance(ch, str) else {"c": ch["c"], "i": int(ch.get("i", 0))})
    return sorted(out, key=lambda x: x["i"])


def place_chords(blocks: list[dict], changes: list[tuple[float, str]]) -> list[dict]:
    """Put each chord change on the syllable being sung, or in an instrumental block between lines."""
    lines = [i for i, b in enumerate(blocks) if b["type"] == "line" and b["words"]]
    for i in lines:
        for w in blocks[i]["words"]:
            w["chords"] = []
    interludes: dict[int, list[str]] = {}   # block index -> chords played before it
    tail: list[str] = []                      # chords after the last line

    for t, name in changes:
        placed = False
        for n, i in enumerate(lines):
            words = blocks[i]["words"]
            start, end = words[0]["start"], words[-1]["end"]
            if start - CHORD_LEAD <= t <= end + 0.3:
                # the word whose time slot holds t (from just before it starts until just before the next one)
                k = 0
                while k + 1 < len(words) and t >= words[k + 1]["start"] - CHORD_LEAD:
                    k += 1
                w = words[k]
                if t <= w["end"] + 0.25:
                    idx = _syllable_at(w, t)
                else:
                    idx = len(w["text"])  # played in a pause after the word
                w["chords"].append({"c": name, "i": idx})
                placed = True
                break
            if t < start:
                if t >= start - PICKUP:
                    words[0]["chords"].append({"c": name, "i": syllable_starts(words[0]["text"])[0]})
                else:
                    interludes.setdefault(i, []).append(name)
                placed = True
                break
        if not placed:
            tail.append(name)

    # The chord playing when a verse starts is always shown on its first syllable.
    for n, i in enumerate(lines):
        first = blocks[i]["words"][0]
        starts_section = n == 0 or i - 1 >= 0 and blocks[i - 1]["type"] in ("section", "break") \
            or i in interludes
        first_idx = syllable_starts(first["text"])[0]
        if starts_section and not any(c["i"] <= first_idx for c in first["chords"]):
            current = _chord_at(changes, first["start"])
            if current:
                first["chords"].insert(0, {"c": current, "i": first_idx})
    for i in lines:  # same chord twice in a row on one word: keep the first
        for w in blocks[i]["words"]:
            kept: list[dict] = []
            for ch in sorted(w["chords"], key=lambda x: x["i"]):
                if not kept or kept[-1]["c"] != ch["c"]:
                    kept.append(ch)
            w["chords"] = kept

    out: list[dict] = []
    for i, b in enumerate(blocks):
        if i in interludes:
            out.append({"type": "instrumental", "chords": _dedupe(interludes[i])})
        out.append(b)
    if tail:
        out.append({"type": "instrumental", "chords": _dedupe(tail)})
    return out


def _dedupe(names: list[str]) -> list[str]:
    out: list[str] = []
    for n in names:
        if not out or out[-1] != n:
            out.append(n)
    return out


def vocal_onsets(slug: str):
    """Times where a sung syllable starts, from the vocals stem (None if it can't be read)."""
    try:
        import librosa
        import numpy as np

        from . import audio_io

        y = audio_io.load(lyrics.vocals_path(slug), 16000, 2).mean(axis=0)
        env = librosa.onset.onset_strength(y=y, sr=16000, hop_length=160)
        return np.asarray(librosa.onset.onset_detect(onset_envelope=env, sr=16000, hop_length=160,
                                                     units="time", backtrack=True))
    except Exception:  # noqa: BLE001
        return None


def build(slug: str) -> dict:
    folder = library.song_dir(slug)
    lyr = lyrics.read(slug)
    if not lyr or not lyr.get("words"):
        raise RuntimeError("No lyrics yet: run 'Find lyrics' first.")
    analysis = library.read_analysis(folder) or {}
    if lyr.get("pasted_text"):
        blocks = lyrics.align(lyrics.parse_pasted(lyr["pasted_text"]), lyr["words"])
        source = "pasted"
    else:
        blocks = lyrics.whisper_lines(lyr)
        source = "whisper"
    onsets = vocal_onsets(slug)
    for b in blocks:
        if b["type"] == "line":
            for w in b["words"]:
                w["syl"] = syllable_times(w, onsets)
    blocks = place_chords(blocks, _chord_changes(analysis))
    tempo = analysis.get("tempo") or {}
    cifra = {
        "version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "title": library.song_summary(folder)["title"],
        "key": (analysis.get("key") or {}).get("name"),
        "bpm": tempo.get("bpm"),
        "time_signature": tempo.get("time_signature"),
        "lyrics_source": source,
        "match": lyrics.match_ratio(blocks),     # share of pasted words found in the singing
        "edited": False,
        "blocks": blocks,
    }
    save(slug, cifra)
    return cifra


def read(slug: str) -> dict | None:
    p = library.song_dir(slug) / "cifra.json"
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def save(slug: str, cifra: dict) -> None:
    p = library.song_dir(slug) / "cifra.json"
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cifra, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


# --- key change and capo -----------------------------------------------------------------
def shown_key(cifra: dict, transpose: int) -> str | None:
    return music.transpose_key(cifra["key"], transpose) if cifra.get("key") else None


def chord_namer(cifra: dict, transpose: int, capo: int):
    """Chord names as played: in the new key, then as shapes with a capo."""
    sounding_key = shown_key(cifra, transpose)
    shape_key = music.transpose_key(sounding_key, -capo) if sounding_key and capo else sounding_key
    flats = music.uses_flats(shape_key)
    return lambda c: music.transpose_chord(c, transpose - capo, flats)


def header_lines(cifra: dict, transpose: int, capo: int) -> list[str]:
    key = shown_key(cifra, transpose)
    parts = []
    if key:
        k = f"Key: {key}"
        if capo:
            k += f" (Capo {capo}: {music.transpose_key(key, -capo).split()[0]} shapes)"
        parts.append(k)
    if cifra.get("bpm"):
        parts.append(f"{round(cifra['bpm'])} BPM")
    if cifra.get("time_signature"):
        parts.append(cifra["time_signature"])
    return [cifra.get("title") or "", " · ".join(parts)]


# --- plain text ------------------------------------------------------------------------------
def _text_pair(words: list[dict], name) -> tuple[str, str]:
    """Chord line + lyric line, each chord above its syllable, never overlapping."""
    chord_line, lyric_line = "", ""
    for w in words:
        if lyric_line:
            lyric_line += " "
        chs = chords_of(w)
        base = len(lyric_line)
        if chs and chord_line:
            # the previous chord is still in the way: push this word along
            need = len(chord_line) + 1 - (base + chs[0]["i"])
            if need > 0:
                lyric_line += " " * need
                base += need
        for ch in chs:
            col = max(base + min(ch["i"], len(w["text"])), len(chord_line) + 1 if chord_line else 0)
            chord_line += " " * (col - len(chord_line)) + name(ch["c"])
        lyric_line += w["text"]
    return chord_line.rstrip(), lyric_line


def render_text(cifra: dict, transpose: int = 0, capo: int = 0) -> str:
    name = chord_namer(cifra, transpose, capo)
    title, info = header_lines(cifra, transpose, capo)
    out = [title, info, ""]
    for b in cifra["blocks"]:
        if b["type"] == "section":
            out += ["", f"[{b['text']}]"]
        elif b["type"] == "break":
            out.append("")
        elif b["type"] == "instrumental":
            names = [name(c) for c in b["chords"]]
            for k in range(0, len(names), 8):
                out.append("| " + " | ".join(names[k:k + 8]) + " |")
        elif b["type"] == "line":
            chords, words = _text_pair(b["words"], name)
            if chords:
                out.append(chords)
            out.append(words)
    text = "\n".join(out)
    while "\n\n\n" in text:
        text = text.replace("\n\n\n", "\n\n")
    return text.strip() + "\n"


def render_html(cifra: dict, transpose: int = 0, capo: int = 0) -> str:
    """The same chart as render_text, as HTML for pasting into Word, Pages or Google Docs:
    a fixed-width font (so each chord stays over its syllable), chords bold in colour, section
    names bold. Spaces are kept as non-breaking spaces, which word processors don't squash."""
    import html as h

    name = chord_namer(cifra, transpose, capo)
    title, info = header_lines(cifra, transpose, capo)
    mono = "font-family:'Courier New',Courier,monospace;font-size:11pt;margin:0;white-space:pre"

    def line(text: str, style: str = "") -> str:
        body = h.escape(text).replace(" ", "&nbsp;") or "&nbsp;"
        return f'<p style="{mono}{";" + style if style else ""}">{body}</p>'

    chord_style = "font-weight:bold;color:#b45309"
    out = [f'<p style="font-family:Arial,sans-serif;font-size:16pt;font-weight:bold;margin:0 0 2pt">{h.escape(title)}</p>',
           f'<p style="font-family:Arial,sans-serif;font-size:10pt;color:#555555;margin:0 0 10pt">{h.escape(info)}</p>']
    blank = False
    for b in cifra["blocks"]:
        if b["type"] == "section":
            out.append(f'<p style="{mono};font-weight:bold;margin-top:8pt">[{h.escape(b["text"])}]</p>')
            blank = False
        elif b["type"] == "break":
            if not blank:
                out.append(line(""))
                blank = True
        elif b["type"] == "instrumental":
            names = [name(c) for c in b["chords"]]
            for k in range(0, len(names), 8):
                out.append(line("| " + " | ".join(names[k:k + 8]) + " |", chord_style))
            blank = False
        elif b["type"] == "line":
            chords, words = _text_pair(b["words"], name)
            if chords:
                out.append(line(chords, chord_style))
            out.append(line(words))
            blank = False
    return "<html><body>\n" + "\n".join(out) + "\n</body></html>\n"


# --- PDF ----------------------------------------------------------------------------------------
def render_pdf(cifra: dict, transpose: int = 0, capo: int = 0) -> bytes:
    from reportlab.lib.colors import HexColor
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.pdfgen import canvas

    name = chord_namer(cifra, transpose, capo)
    width, height = A4
    margin = 18 * mm
    right = width - margin
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    title, info = header_lines(cifra, transpose, capo)
    c.setTitle(title)
    c.setAuthor("CBL Stems")

    LYRIC, CHORD = ("Helvetica", 11.5), ("Helvetica-Bold", 10.5)
    chord_colour, grey = HexColor("#b45309"), HexColor("#666666")
    y = height - margin

    def new_page():
        nonlocal y
        c.showPage()
        y = height - margin
        c.setFont("Helvetica", 8)
        c.setFillColor(grey)
        c.drawRightString(right, y + 6, f"{title} (cont.)")
        y -= 14

    def need(h):
        if y - h < margin:
            new_page()

    c.setFont("Helvetica-Bold", 18)
    c.drawString(margin, y - 14, title)
    c.setFont("Helvetica", 10)
    c.setFillColor(grey)
    c.drawString(margin, y - 30, info)
    y -= 50

    for b in cifra["blocks"]:
        if b["type"] == "section":
            need(30)
            y -= 6
            c.setFont("Helvetica-Bold", 11)
            c.setFillColor(HexColor("#111111"))
            c.drawString(margin, y - 11, b["text"])
            y -= 18
        elif b["type"] == "break":
            y -= 8
        elif b["type"] == "instrumental":
            text = "| " + " | ".join(name(ch) for ch in b["chords"]) + " |"
            need(18)
            c.setFont(*CHORD)
            c.setFillColor(chord_colour)
            # wrap long interludes
            line = ""
            for part in text.split(" "):
                if stringWidth(line + " " + part, *CHORD) > right - margin and line:
                    c.drawString(margin, y - 11, line)
                    y -= 15
                    need(15)
                    line = part
                else:
                    line = (line + " " + part).strip()
            c.drawString(margin, y - 11, line)
            y -= 19
        elif b["type"] == "line":
            words = b["words"]
            has_chords = any(w.get("chords") for w in words)
            row_h = (13 if has_chords else 0) + 16
            need(row_h)
            x = margin
            chord_end = -1e9
            space = stringWidth(" ", *LYRIC)
            for w in words:
                chs = chords_of(w)
                ww = stringWidth(w["text"], *LYRIC)
                if x + ww > right and x > margin:  # wrap onto a new pair of rows
                    y -= row_h
                    need(row_h)
                    x, chord_end = margin, -1e9
                if chs:
                    first_off = stringWidth(w["text"][: chs[0]["i"]], *LYRIC)
                    if x + first_off < chord_end + 4:  # don't let chords overlap: move the word along
                        x = chord_end + 4 - first_off
                    c.setFont(*CHORD)
                    c.setFillColor(chord_colour)
                    for ch in chs:
                        cx = max(x + stringWidth(w["text"][: ch["i"]], *LYRIC), chord_end + 4)
                        label = name(ch["c"])
                        c.drawString(cx, y - 10, label)
                        chord_end = cx + stringWidth(label, *CHORD)
                c.setFont(*LYRIC)
                c.setFillColor(HexColor("#111111"))
                c.drawString(x, y - (13 if has_chords else 0) - 11, w["text"])
                x += ww + space
            y -= row_h + 2
    c.setFont("Helvetica", 7)
    c.setFillColor(grey)
    c.drawString(margin, margin - 10, "Made with CBL Stems: chords and lyrics found automatically, check before use.")
    c.save()
    return buf.getvalue()


# --- editing one line, written ChordPro-style: "Can[C]tai que o Sal[G]vador" --------------------------
def to_chordpro(line: dict, name=lambda c: c) -> str:
    parts = []
    for w in line["words"]:
        text = w["text"]
        out, last = "", 0
        for ch in chords_of(w):
            i = min(ch["i"], len(text))
            out += text[last:i] + f"[{name(ch['c'])}]"
            last = i
        parts.append(out + text[last:])
    return " ".join(parts)


def from_chordpro(text: str, old: dict, unname=lambda c: c) -> dict:
    """Parse an edited line. Words keep their times if the words didn't change; otherwise the
    line's time span is shared out by word length."""
    import re

    tokens = text.split()
    words: list[dict] = []
    pending: list[str] = []  # chords typed on their own before a word
    for tok in tokens:
        clean, chs, pos = "", [], 0
        for m in re.finditer(r"\[([^\]]*)\]|([^\[]+)", tok):
            if m.group(1) is not None:
                if m.group(1).strip():
                    chs.append({"c": unname(m.group(1).strip()), "i": len(clean)})
            else:
                clean += m.group(2)
        if not clean:  # only chords: they go on the next word (or after the last one)
            pending += [c["c"] for c in chs]
            continue
        chs = [{"c": c, "i": 0} for c in pending] + chs
        pending = []
        words.append({"text": clean, "chords": chs})
    if pending and words:
        words[-1]["chords"] += [{"c": c, "i": len(words[-1]["text"])} for c in pending]
    old_words = old.get("words", [])
    if [lyrics.normalise(w["text"]) for w in words] == [lyrics.normalise(w["text"]) for w in old_words]:
        for w, o in zip(words, old_words):
            w["start"], w["end"] = o["start"], o["end"]
    elif words and old_words:
        start, end = old_words[0]["start"], old_words[-1]["end"]
        total = sum(len(w["text"]) + 1 for w in words)
        t = start
        for w in words:
            d = (end - start) * (len(w["text"]) + 1) / total
            w["start"], w["end"] = round(t, 3), round(t + d * 0.9, 3)
            t += d
    return {"type": "line", "words": words}
