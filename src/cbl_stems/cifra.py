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


def place_chords(blocks: list[dict], changes: list[tuple[float, str]]) -> list[dict]:
    """Put each chord change on a word, or in an instrumental block between lines."""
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
            if start - CHORD_LEAD <= t <= end:
                # the word sung at (or just after) the chord change
                target = next((w for w in words if w["start"] >= t - CHORD_LEAD), words[-1])
                target["chords"].append(name)
                placed = True
                break
            if t < start:
                if t >= start - PICKUP:
                    words[0]["chords"].append(name)
                else:
                    interludes.setdefault(i, []).append(name)
                placed = True
                break
        if not placed:
            tail.append(name)

    # The chord playing when a verse starts is always shown on its first word.
    for n, i in enumerate(lines):
        first = blocks[i]["words"][0]
        starts_section = n == 0 or i - 1 >= 0 and blocks[i - 1]["type"] in ("section", "break") \
            or i in interludes
        if starts_section and not first["chords"]:
            current = _chord_at(changes, first["start"])
            if current:
                first["chords"].append(current)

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
    chord_line, lyric_line = "", ""
    for w in words:
        if lyric_line:
            lyric_line += " "
        names = " ".join(name(c) for c in w.get("chords", []))
        if names:
            col = len(lyric_line)
            if len(chord_line) > col - 1 and chord_line:
                # the previous chord is still in the way: push this word along
                pad = len(chord_line) + 1 - col
                lyric_line += " " * pad
                col += pad
            chord_line += " " * (col - len(chord_line)) + names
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
                names = " ".join(name(ch) for ch in w.get("chords", []))
                ww = stringWidth(w["text"], *LYRIC)
                if x + ww > right and x > margin:  # wrap onto a new pair of rows
                    y -= row_h
                    need(row_h)
                    x, chord_end = margin, -1e9
                if names:
                    if x < chord_end + 4:
                        x = chord_end + 4
                    c.setFont(*CHORD)
                    c.setFillColor(chord_colour)
                    c.drawString(x, y - 10, names)
                    chord_end = x + stringWidth(names, *CHORD)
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
