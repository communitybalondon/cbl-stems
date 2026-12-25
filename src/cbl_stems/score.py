"""Sheet music (M8): a stem's notes on the song's beat grid, written out as MusicXML.

The notes are placed by BEATS, not seconds: each note's start and end are measured in beats of
the detected grid (analysis.json), so a live, drifting tempo still lands in the right bars. Then:

1. Rhythm: within each beat the starts are snapped to straight 16ths or to triplet eighths,
   whichever fits (straight wins when it's close). "Simplify" uses a coarser grid and drops
   very short notes.
2. One note at a time (bass, vocals): each note ends where the next begins at the latest.
3. Notation: notes and rests are split at barlines and beats into values that read well
   (16th, eighth, dotted eighth, quarter, half on strong beats, ...), tied where they're split.
4. Key signature from the song's key (after any key change), sharps or flats to suit it;
   chord names above the staff from the current chord finder; lyrics under a vocal line
   from the cifra's syllable times.

Bass is written an octave above where it sounds, on the bass clef (as bass parts always are);
a low voice is written an octave up on the treble clef (as in hymn books: men sing it an octave
lower). Both carry <transpose> so MuseScore plays them at the right pitch.

score_for() returns the MusicXML plus the beat <-> tick map the browser needs for its cursor.
"""

from __future__ import annotations

import bisect
import json
import re
from dataclasses import dataclass
from xml.sax.saxutils import escape

import numpy as np

from . import library, music

DIV = 12                       # MusicXML divisions per quarter note (16ths = 3, triplet eighths = 4)
TICKS_PER_QUARTER = 960        # alphaTab's ticks
STEMS = ("vocals", "piano", "guitar", "bass")
SIMPLIFY = ("detailed", "simple", "very simple")

KEY_FIFTHS = {"C": 0, "G": 1, "D": 2, "A": 3, "E": 4, "B": 5, "F#": 6, "Gb": -6, "Db": -5, "Ab": -4,
              "Eb": -3, "Bb": -2, "F": -1, "C#": 7, "Cb": -7}
NEUTRAL = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]   # C major / A minor

# note value names by length in divisions (straight values)
VALUES = {3: ("16th", 0), 6: ("eighth", 0), 9: ("eighth", 1), 12: ("quarter", 0), 18: ("quarter", 1),
          24: ("half", 0), 36: ("half", 1), 48: ("whole", 0), 72: ("whole", 1)}
TRIPLET_VALUES = {4: "eighth", 8: "quarter"}   # inside a triplet beat (3 in the time of 2)


# --- the metre ---------------------------------------------------------------------------------
@dataclass
class Metre:
    label: str          # "4/4", "6/8", ...
    beats: int          # beats per bar (as the grid counts them)
    beat_div: int       # divisions per beat
    num: int            # time signature
    den: int
    compound: bool

    @property
    def bar_div(self) -> int:
        return self.beats * self.beat_div


def metre_of(label: str, beats_per_bar: int) -> Metre:
    try:
        num, den = (int(x) for x in label.split("/"))
    except ValueError:
        num, den = beats_per_bar, 4
    if den == 8 and num % 3 == 0 and num // 3 == beats_per_bar:     # 6/8, 9/8, 12/8: dotted-quarter beats
        return Metre(label, beats_per_bar, 18, num, den, True)
    if den == 8:                                                   # 7/8, 5/8: eighth-note beats
        return Metre(label, beats_per_bar, 6, num, den, False)
    return Metre(label, beats_per_bar, 12, num, den, False)


def grids(m: Metre, simplify: int) -> tuple[int, int, bool]:
    """(fine straight slots per beat, slots per beat to write with, may a beat be a triplet?)"""
    if m.compound:
        return 6, (6 if simplify == 0 else 3), False
    if m.beat_div == 6:
        return 2, (2 if simplify == 0 else 1), False
    return 4, (4 if simplify == 0 else 2), simplify < 2


# --- time in beats -------------------------------------------------------------------------------
class BeatMap:
    """Song time <-> fractional beat index on the detected grid, extended before and after it."""

    def __init__(self, beats: list[float], pad: int = 64):
        b = np.asarray(beats, dtype=float)
        if len(b) < 2:
            raise ValueError("Not enough beats to write a score: analyse the song first.")
        step = float(np.median(np.diff(b)))
        before = b[0] - step * np.arange(pad, 0, -1)
        after = b[-1] + step * np.arange(1, pad + 1)
        self.times = np.concatenate([before, b, after])
        self.offset = pad                        # grid beat 0 is index `pad` here

    def beat(self, t: float) -> float:
        """Fractional beat number (0 = the grid's first beat)."""
        return float(np.interp(t, self.times, np.arange(len(self.times)))) - self.offset

    def time(self, beat: float) -> float:
        return float(np.interp(beat + self.offset, np.arange(len(self.times)), self.times))


# --- quantising ---------------------------------------------------------------------------------
GAP_FILL = (0.25, 0.5, 1.0)   # beats: a shorter gap before the next note is closed (legato), per simplify level


def snap_notes(notes: list[list[float]], bm: BeatMap, m: Metre, simplify: int,
               first_beat: int) -> list[tuple[int, int, int, float]]:
    """Notes [start s, end s, pitch, velocity] -> (start div, end div, pitch, velocity) on the
    rhythm grid, counted in divisions from the start of the first bar (`first_beat`)."""
    fine, coarse, allow_triplets = grids(m, simplify)
    min_beats = (0.0, 0.18, 0.35)[min(simplify, 2)]
    events = []
    for s, e, p, v in sorted(notes, key=lambda n: (n[0], -n[2])):
        bs, be = bm.beat(s) - first_beat, bm.beat(e) - first_beat
        if be - bs < min_beats or (simplify and v < 0.2):
            continue
        events.append([bs, be, int(p), float(v)])
    if not events:
        return []

    # The notes and the beat grid can be a little out (the note finder's and the beat finder's
    # timing): the typical offset of the starts that are close to a beat is taken off.
    near = [x - round(x) for x, *_ in events if abs(x - round(x)) < 0.15]
    shift = float(np.median(near)) if len(near) >= 8 else 0.0
    for ev in events:
        ev[0] -= shift
        ev[1] -= shift

    # A beat is written as a triplet only if its notes clearly sit on thirds of the beat.
    def beat_of(x: float) -> int:
        return int(np.floor(x + 0.5 / fine))

    by_beat: dict[int, list[float]] = {}
    for bs, *_ in events:
        by_beat.setdefault(beat_of(bs), []).append(bs - beat_of(bs))

    def is_triplet(fracs: list[float]) -> bool:
        if not allow_triplets:
            return False
        on_thirds = sum(1 for f in fracs if min(abs(f - 1 / 3), abs(f - 2 / 3)) < 0.05)
        straight = sum(min(abs(f - k / fine) for k in range(fine + 1)) ** 2 for f in fracs)
        third = sum(min(abs(f - k / 3) for k in range(4)) ** 2 for f in fracs)
        return on_thirds >= (1 if simplify == 0 else 2) and straight > 2.5 * third + 1e-4

    triplets = {b for b, f in by_beat.items() if is_triplet(f)}

    def snap(x: float) -> int:
        b = beat_of(x)
        n = 3 if b in triplets else coarse
        k = round((x - b) * n)
        return b * m.beat_div + int(k) * (m.beat_div // n)

    out = []
    for bs, be, p, v in events:
        a = snap(bs)
        n = 3 if beat_of(bs) in triplets else coarse
        z = max(snap(be), a + m.beat_div // n)
        if a >= 0:
            out.append((a, z, p, v))
    return out


def one_line(events: list[tuple[int, int, tuple[int, ...]]], m: Metre, simplify: int) -> list[tuple[int, int, tuple[int, ...]]]:
    """One note (or chord) at a time: a later start cuts the one before; same start: keep the
    longer; a short gap before the next is closed (legato)."""
    ordered = sorted(events, key=lambda x: (x[0], -(x[1] - x[0])))
    out: list[list] = []
    fill = GAP_FILL[min(simplify, 2)] * m.beat_div
    for a, z, ps in ordered:
        if out and out[-1][0] == a:
            continue
        if out and (out[-1][1] > a or a - out[-1][1] < fill):
            out[-1][1] = a
        out.append([a, z, ps])
    return [(a, z, ps) for a, z, ps in out if z > a]


def quantise(notes: list[list[float]], bm: BeatMap, m: Metre, simplify: int,
             first_beat: int, top: int | None = None) -> list[tuple[int, int, int]]:
    """A one-note-at-a-time part (bass, vocals): (start div, end div, pitch)."""
    snapped = snap_notes(notes, bm, m, simplify, first_beat)
    line = one_line([(a, z, (p,)) for a, z, p, _ in snapped], m, simplify)
    kept = [(a, z, ps[0]) for a, z, ps in line]
    if simplify:
        kept = fold_octaves(kept, top=top)
    return kept


MAX_CHORD = (6, 4, 3)   # notes per hand in a piano chord, per simplify level


def piano_hands(snapped: list[tuple[int, int, int, float]], m: Metre, simplify: int
                ) -> tuple[list[tuple[int, int, tuple[int, ...]]], list[tuple[int, int, tuple[int, ...]]]]:
    """Piano notes -> (right hand, left hand) chords for a grand staff. Notes from middle C up go
    to the right hand, below F#3 to the left; in between, to the hand that's been playing
    nearest. Notes starting together are a chord; each hand is written one chord at a time."""
    groups: dict[int, list[tuple[int, int, float]]] = {}
    for a, z, p, v in snapped:
        groups.setdefault(a, []).append((z, p, v))
    right, left = [], []
    r_mean, l_mean = 67.0, 48.0
    for a in sorted(groups):
        hands: dict[str, list[tuple[int, int, float]]] = {"r": [], "l": []}
        for z, p, v in groups[a]:
            side = "r" if p >= 60 else "l" if p < 54 else ("r" if abs(p - r_mean) < abs(p - l_mean) else "l")
            hands[side].append((z, p, v))
        for side, notes, out in (("r", hands["r"], right), ("l", hands["l"], left)):
            if not notes:
                continue
            cap = MAX_CHORD[min(simplify, 2)]
            uniq = sorted({p for _, p, _ in notes})
            if len(uniq) > cap:   # keep the outer notes and the loudest inner ones
                loud = sorted(notes, key=lambda n: -n[2])
                keep = {uniq[0], uniq[-1]}
                for _, p, _ in loud:
                    if len(keep) >= cap:
                        break
                    keep.add(p)
                uniq = sorted(keep)
            z = int(np.median([z for z, _, _ in notes]))
            out.append((a, max(z, a + 1), tuple(uniq)))
            mean = float(np.mean(uniq))
            if side == "r":
                r_mean = 0.7 * r_mean + 0.3 * mean
            else:
                l_mean = 0.7 * l_mean + 0.3 * mean
    return one_line(right, m, simplify), one_line(left, m, simplify)


SLASH = 71   # B4: rhythm slashes sit on the middle line of the treble staff


def guitar_slashes(snapped: list[tuple[int, int, int, float]], m: Metre, simplify: int
                   ) -> list[tuple[int, int, tuple[int, ...]]]:
    """Guitar as rhythm slashes under the chord names. Detailed: a slash where the strums start
    (notes starting together); Simple / Very simple: one slash per beat while the guitar plays."""
    if not snapped:
        return []
    if simplify == 0:
        starts: dict[int, int] = {}
        for a, z, _, _ in snapped:
            starts[a] = max(starts.get(a, a), z)
        return one_line([(a, z, (SLASH,)) for a, z in starts.items()], m, simplify)
    playing = set()
    for a, z, _, _ in snapped:
        playing.update(range(a // m.beat_div, max(a // m.beat_div, (z - 1) // m.beat_div) + 1))
    return [(b * m.beat_div, (b + 1) * m.beat_div, (SLASH,)) for b in sorted(playing)]


BASS_STRINGS = [23, 28, 33, 38, 43]   # 5-string bass, sounding: B0 E1 A1 D2 G2
MAX_FRET = 20


def bass_tab(pitches: list[int]) -> list[tuple[int, int] | None]:
    """String and fret for each bass note (MusicXML numbering: string 1 = the highest, G),
    chosen to keep the hand moving as little as possible (a Viterbi path over the strings)."""
    if not pitches:
        return []
    cands = [[(s, p - o) for s, o in enumerate(BASS_STRINGS) if 0 <= p - o <= MAX_FRET] for p in pitches]
    INF = float("inf")
    prev_cost: dict[tuple[int, int], float] = {}
    back: list[dict[tuple[int, int], tuple[int, int] | None]] = []
    for i, cs in enumerate(cands):
        cost, how = {}, {}
        for c in cs:
            s, f = c
            own = 0.15 * f + (0.0 if f else 0.1)          # low positions are easier; open strings fine
            if not prev_cost:
                cost[c], how[c] = own, None
                continue
            best, arg = INF, None
            for (ps, pf), pc in prev_cost.items():
                move = abs(f - pf) if f and pf else 0.5 if (f == 0) != (pf == 0) else 0
                step = pc + own + move + 0.3 * abs(s - ps)
                if step < best:
                    best, arg = step, (ps, pf)
            cost[c], how[c] = best, arg
        if cost:
            prev_cost = cost
        back.append(how)
    # walk back
    out: list[tuple[int, int] | None] = [None] * len(cands)
    cur = min(prev_cost, key=prev_cost.get) if prev_cost else None
    for i in range(len(cands) - 1, -1, -1):
        if cur is None or cur not in back[i]:
            out[i] = None
            continue
        out[i] = (len(BASS_STRINGS) - cur[0], cur[1])
        cur = back[i][cur]
    return out


def fold_octaves(events: list[tuple[int, int, int]], span: int = 6, top: int | None = None) -> list[tuple[int, int, int]]:
    """A note an octave or more away from the notes around it is usually the note finder hearing
    an overtone (bass) or slipping an octave (voice): move it back next to its neighbours."""
    pitches = [p for _, _, p in events]
    out = []
    for i, (a, z, p) in enumerate(events):
        around = pitches[max(0, i - span): i] + pitches[i + 1: i + 1 + span]
        if len(around) >= 3:
            mid = float(np.median(around))
            while p - mid >= 10:
                p -= 12
            while mid - p >= 10:
                p += 12
        while top is not None and p > top:   # e.g. bass: above G3 it's almost always an overtone
            p -= 12
        out.append((a, z, p))
    return out


def beat_grid_kinds(events: list[tuple], m: Metre) -> set[int]:
    """Beats (by index) whose notes sit on triplet slots: those beats are written as triplets."""
    trip = set()
    for a, z, *_ in events:
        for x in (a, z):
            b, r = divmod(x, m.beat_div)
            if not m.compound and m.beat_div == 12 and r in (4, 8):
                trip.add(b)
    return trip


# --- spelling -----------------------------------------------------------------------------------
def key_names(key: str | None) -> tuple[list[str], int, str]:
    """Pitch-class names, key-signature fifths and mode for a key name like 'Eb major'."""
    tonic, mode = (key.split() + ["major"])[:2] if key else ("C", "major")
    major_tonic = tonic if mode == "major" else music.FLATS[(music.PC.get(tonic, 0) + 3) % 12] \
        if music.uses_flats(key) else music.SHARPS[(music.PC.get(tonic, 0) + 3) % 12]
    fifths = KEY_FIFTHS.get(major_tonic, 0)
    names = music.FLATS if fifths < 0 else music.SHARPS if fifths > 0 else NEUTRAL
    return names, fifths, mode


def pitch_xml(midi: int, names: list[str]) -> str:
    name = names[midi % 12]
    step, alter = name[0], {"#": 1, "b": -1}.get(name[1:2], 0)
    octave = midi // 12 - 1
    if name in ("Cb",):
        octave += 1
    alter_xml = f"<alter>{alter}</alter>" if alter else ""
    return f"<pitch><step>{step}</step>{alter_xml}<octave>{octave}</octave></pitch>"


# --- chords -------------------------------------------------------------------------------------
KINDS = [  # (suffix, MusicXML kind)
    ("maj7", "major-seventh"), ("m7b5", "half-diminished"), ("m7", "minor-seventh"), ("mMaj7", "major-minor"),
    ("m9", "minor-ninth"), ("m6", "minor-sixth"), ("m", "minor"), ("dim7", "diminished-seventh"),
    ("dim", "diminished"), ("aug", "augmented"), ("sus4", "suspended-fourth"), ("sus2", "suspended-second"),
    ("7sus4", "suspended-fourth"), ("13", "dominant-13th"), ("11", "dominant-11th"), ("9", "dominant-ninth"),
    ("7", "dominant"), ("6", "major-sixth"), ("5", "power"), ("", "major"),
]


def harmony_xml(chord: str) -> str:
    m = re.match(r"^([A-G][#b]?)([^/]*)(?:/([A-G][#b]?))?$", chord)
    if not m:
        return ""
    root, quality, bass = m.groups()
    kind = next((k for suf, k in KINDS if quality == suf), "major")

    def note(tag: str, name: str) -> str:
        alter = {"#": 1, "b": -1}.get(name[1:2], 0)
        alter_xml = f"<{tag}-alter>{alter}</{tag}-alter>" if alter else ""
        return f"<{tag}-step>{name[0]}</{tag}-step>{alter_xml}"

    bass_xml = f"<bass>{note('bass', bass)}</bass>" if bass else ""
    return (f'<harmony print-frame="no"><root>{note("root", root)}</root>'
            f'<kind text="{escape(quality, {chr(34): "&quot;"})}">{kind}</kind>{bass_xml}</harmony>')


# --- lyrics -------------------------------------------------------------------------------------
VOWELS = "aeiouyáéíóúâêôãõàèìòùäëïöüAEIOUYÁÉÍÓÚÂÊÔÃÕÀÈÌÒÙ"


ONSETS = {"ph", "th", "ch", "sh", "wh", "lh", "nh", "qu", "gu", "br", "cr", "dr", "fr", "gr", "pr", "tr", "vr",
          "bl", "cl", "fl", "gl", "pl"}


def syllables(word: str, count: int, english: bool = False) -> list[str]:
    """Split a word into `count` sung syllables, roughly: at vowel groups, with one consonant (or
    a pair like "ph", "gr", "lh") going with the next vowel. faithful -> faith-ful,
    triumphant -> tri-um-phant, alegria -> a-le-gria. In English a final silent e isn't a syllable."""
    if count <= 1 or len(word) < 2:
        return [word] + [""] * max(0, count - 1)
    groups = [(g.start(), g.end()) for g in re.finditer(f"[{VOWELS}]+", word)]
    if english and len(groups) > 1 and re.search(r"[^aeiouy]e[sd]?[^a-z]*$", word.lower()) \
            and word.lower().rstrip(",.;:!?'\"").endswith(("e", "es", "ed")):
        groups = groups[:-1]
    cuts: list[int] = []
    for (_, prev_end), (g, _) in zip(groups, groups[1:]):
        run = word[prev_end:g]
        if len(run) <= 1:
            cut = prev_end if not run else g - 1
        elif run[-2:].lower() in ONSETS:
            cut = g - 2
        else:
            cut = g - 1
        cuts.append(cut)
    parts = [word[i:j] for i, j in zip([0] + cuts, cuts + [len(word)]) if word[i:j]]
    while len(parts) > count:      # more vowel groups than sung notes: join from the end
        parts[-2:] = [parts[-2] + parts[-1]]
    while len(parts) < count:      # held over more notes than it has syllables
        parts.append("")
    return parts


def sung_syllables(slug: str) -> list[tuple[float, str, str]]:
    """(song time, text, syllabic) for each sung syllable: from the cifra (pasted or edited
    lyrics, with a time per syllable), else Whisper's words."""
    d = library.song_dir(slug)
    out: list[tuple[float, str, str]] = []
    try:
        cifra = json.loads((d / "cifra.json").read_text(encoding="utf-8"))
        words = [w for b in cifra.get("blocks", []) if b.get("type") == "line" for w in b.get("words", [])]
    except (OSError, ValueError):
        words = []
    try:
        lyr = json.loads((d / "lyrics.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        lyr = {}
    language = lyr.get("language", "")
    if not words:
        words = lyr.get("words", [])
    english = language == "en"
    for w in words:
        times = w.get("syl") or [w.get("start")]
        times = [t for t in times if t is not None]
        if not times or not w.get("text"):
            continue
        sung = [(t, text) for t, text in zip(times, syllables(w["text"], len(times), english)) if text]
        for k, (t, text) in enumerate(sung):
            kind = "single" if len(sung) == 1 else "begin" if k == 0 else "end" if k == len(sung) - 1 else "middle"
            out.append((float(t), text, kind))
    return out


# --- writing it out -----------------------------------------------------------------------------
@dataclass
class Piece:
    start: int          # divisions from the bar start
    length: int
    pitch: tuple[int, ...] | None   # the note (or chord) it belongs to; None = rest
    tie_start: bool = False
    tie_stop: bool = False
    triplet: str = ""   # "", "start", "mid", "stop", "only"
    note_start: bool = False   # the first piece of a note (lyrics go here)
    note_id: int = -1


def split_bar(events: list[tuple[int, int, int | None, int]], m: Metre, trip_beats: set[int], bar: int,
              chord_beats: set[int]) -> list[Piece]:
    """One bar's notes and rests (bar-relative, covering the bar) -> pieces that read well."""
    pieces: list[Piece] = []
    for a, z, p, nid in events:
        x = a
        while x < z:
            beat, r = divmod(x, m.beat_div)
            gbeat = bar * m.beats + beat
            if r == 0 and gbeat not in trip_beats:
                # whole beats from here: as long a value as reads well
                whole = (z - x) // m.beat_div
                n = 1
                for cand in (4, 3, 2):
                    if cand <= whole and _long_ok(beat, cand, m) and \
                            not any(gbeat + k in chord_beats or gbeat + k in trip_beats for k in range(1, cand)):
                        n = cand
                        break
                length = min(n * m.beat_div, z - x) if whole else 0
                if length and (length in VALUES):
                    pieces.append(Piece(x, length, p, note_id=nid))
                    x += length
                    continue
            # inside one beat
            end = min(z, (beat + 1) * m.beat_div)
            if gbeat in trip_beats and r == 0 and end - x == m.beat_div:
                pieces.append(Piece(x, m.beat_div, p, note_id=nid))   # the whole beat: a plain quarter
                x = end
            elif gbeat in trip_beats:
                for step in _fill(end - x, (8, 4)):
                    pieces.append(Piece(x, step, p, triplet="?", note_id=nid))
                    x += step
            else:
                for step in _fill(end - x, (18, 12, 9, 6, 3) if m.compound else (12, 9, 6, 3)):
                    pieces.append(Piece(x, step, p, note_id=nid))
                    x += step
    # triplet brackets (ties are added across the whole part, in build())
    for i, pc in enumerate(pieces):
        if pc.triplet == "?":
            beat = pc.start // m.beat_div
            first = i == 0 or pieces[i - 1].triplet == "" or pieces[i - 1].start // m.beat_div != beat
            last = i + 1 == len(pieces) or pieces[i + 1].triplet == "" or pieces[i + 1].start // m.beat_div != beat
            pc.triplet = "only" if first and last else "start" if first else "stop" if last else "mid"
    return pieces


def _long_ok(beat: int, n: int, m: Metre) -> bool:
    """May a note of n beats start on this beat (no half note across the middle of a 4/4 bar...)."""
    if n == m.beats:
        return beat == 0
    if m.beats == 4:
        return (n == 2 and beat in (0, 2)) or (n == 3 and beat == 0)
    if m.beats == 3:
        return n == 2 and beat in (0, 1)
    return n == 2 and beat % 2 == 0


def _fill(length: int, sizes: tuple[int, ...]) -> list[int]:
    out = []
    while length > 0:
        step = next((s for s in sizes if s <= length), sizes[-1])
        out.append(step)
        length -= step
    return out


@dataclass
class Staff:
    events: list[tuple[int, int, tuple[int, ...]]]   # (start div, end div, pitches), one after another
    clef: str = "treble"                               # "treble" or "bass"
    shift: int = 0                                     # written this many semitones above where it sounds
    lyrics: dict[int, tuple[str, str]] | None = None   # event index -> (text, syllabic)
    slash: bool = False                                # rhythm slashes (guitar)
    tab: list[tuple[int, int] | None] | None = None    # per event: (string, fret) (bass)


def _bar_events(events, lo: int, hi: int) -> list[tuple[int, int, tuple[int, ...] | None, int]]:
    """A staff's notes and rests in one bar, bar-relative, covering the whole bar."""
    out: list[tuple[int, int, tuple[int, ...] | None, int]] = []
    x = lo
    for idx, (a, z, ps) in enumerate(events):
        if z <= lo or a >= hi:
            continue
        if a > x:
            out.append((x - lo, a - lo, None, -1 - len(out)))
        out.append((max(a, lo) - lo, min(z, hi) - lo, ps, idx))
        x = min(z, hi)
    if x < hi:
        out.append((x - lo, hi - lo, None, -1 - len(out)))
    return out


def build(staves: list[Staff], m: Metre, n_bars: int, *, key: str | None, chords: list[tuple[int, str]],
          title: str, part_name: str, bpm: float, first_number: int) -> str:
    """The MusicXML of one part (one or two staves: a grand staff for piano)."""
    names, fifths, mode = key_names(key)
    chord_at: dict[int, str] = {}
    for pos, ch in chords:
        chord_at.setdefault(pos, ch)
    chord_beats = {pos // m.beat_div for pos in chord_at}
    bar_len = m.bar_div

    # every staff's pieces, bar by bar; then ties across the barlines
    laid: list[list[list[Piece] | None]] = []
    trip = [beat_grid_kinds(st.events, m) for st in staves]
    for k, st in enumerate(staves):
        rows: list[list[Piece] | None] = []
        for bar in range(n_bars):
            evs = _bar_events(st.events, bar * bar_len, (bar + 1) * bar_len)
            rows.append(None if all(ps is None for _, _, ps, _ in evs) else split_bar(evs, m, trip[k], bar, chord_beats))
        flat = [pc for row in rows if row for pc in row]
        for i, pc in enumerate(flat):
            prev = flat[i - 1] if i else None
            nxt = flat[i + 1] if i + 1 < len(flat) else None
            pc.note_start = not (prev and prev.note_id == pc.note_id)
            if pc.pitch is not None:
                pc.tie_start = bool(nxt and nxt.note_id == pc.note_id)
                pc.tie_stop = bool(prev and prev.note_id == pc.note_id)
        laid.append(rows)

    many = len(staves) > 1
    clef_xml = "".join(
        f'<clef{f" number={chr(34)}{k + 1}{chr(34)}" if many else ""}>'
        + ("<sign>F</sign><line>4</line>" if st.clef == "bass" else "<sign>G</sign><line>2</line>") + "</clef>"
        for k, st in enumerate(staves))
    octave_up = staves[0].shift == 12 and not many
    # sounds an octave lower than written (chromatic and octave-change add up: only the octave here)
    transpose = "<transpose><diatonic>0</diatonic><chromatic>0</chromatic><octave-change>-1</octave-change></transpose>" \
        if octave_up else ""
    tuning = ""
    if staves[0].tab is not None:
        lines = "".join(f'<staff-tuning line="{i + 1}"><tuning-step>{n[0]}</tuning-step><tuning-octave>{n[1]}</tuning-octave></staff-tuning>'
                        for i, n in enumerate([("B", 0), ("E", 1), ("A", 1), ("D", 2), ("G", 2)]))
        tuning = f"<staff-details><staff-lines>5</staff-lines>{lines}</staff-details>"
    beat_type = "eighth" if (m.den == 8 and not m.compound) else "quarter"

    parts = []
    for bar in range(n_bars):
        lo = bar * bar_len
        out = [f'<measure number="{bar + first_number}">']
        if bar == 0:
            staves_xml = f"<staves>{len(staves)}</staves>" if many else ""
            out.append(f"<attributes><divisions>{DIV}</divisions><key><fifths>{fifths}</fifths><mode>{mode}</mode></key>"
                       f"<time><beats>{m.num}</beats><beat-type>{m.den}</beat-type></time>{staves_xml}{clef_xml}"
                       f"{tuning}{transpose}</attributes>")
            dots = "<beat-unit-dot/>" if m.compound else ""
            out.append(f'<direction placement="above"><direction-type><metronome><beat-unit>{beat_type}</beat-unit>{dots}'
                       f"<per-minute>{round(bpm)}</per-minute></metronome></direction-type>"
                       f'<sound tempo="{round(bpm * (1.5 if m.compound else 1), 1)}"/></direction>')
        for k, st in enumerate(staves):
            voice, staff = (1, 1) if k == 0 else (5, 2)
            where = (f"<voice>{voice}</voice>", f"<staff>{staff}</staff>" if many else "")
            if k:
                out.append(f"<backup><duration>{bar_len}</duration></backup>")
            pcs = laid[k][bar]
            pending = sorted(c for c in chord_at if lo <= c < lo + bar_len) if k == 0 else []
            if pcs is None:
                for c in pending:
                    out.append(_harmony_with_offset(chord_at[c], c - lo))
                out.append(f'<note><rest measure="yes"/><duration>{bar_len}</duration>{where[0]}{where[1]}</note>')
                continue
            for pc in pcs:
                if st.slash and pc.pitch is not None and fifths <= -2:
                    pc.pitch = (SLASH - 1,)   # Bb: the middle line's own note in flat keys (no natural sign)
                pos = lo + pc.start
                while pending and pending[0] < pos + pc.length:
                    c = pending.pop(0)
                    out.append(_harmony_with_offset(chord_at[c], c - pos))
                lyric = st.lyrics.get(pc.note_id) if st.lyrics and pc.note_start else None
                tab = st.tab[pc.note_id] if st.tab is not None and pc.pitch is not None and 0 <= pc.note_id < len(st.tab) else None
                out.append(_note_xml(pc, names, st.shift, lyric, where, st.slash, tab))
        out.append("</measure>")
        parts.append("".join(out))

    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 4.0 Partwise//EN" '
            '"http://www.musicxml.org/dtds/partwise.dtd">\n'
            '<score-partwise version="4.0">'
            f"<work><work-title>{escape(title)}</work-title></work>"
            "<identification><encoding><software>CBL Stems</software></encoding></identification>"
            f'<part-list><score-part id="P1"><part-name>{escape(part_name)}</part-name></score-part></part-list>'
            f'<part id="P1">{"".join(parts)}</part></score-partwise>\n')


def align_lyrics(starts: list[int], lyrics: list[tuple[int, str, str]], beat_div: int) -> dict[int, tuple[str, str]]:
    """Syllables onto notes, in order: each syllable on its own note, as close in time as
    possible (a dynamic-programming match; a syllable with no note near it is left out)."""
    if not starts or not lyrics:
        return {}
    syl = sorted(lyrics)
    n, k = len(syl), len(starts)
    far = 1.5 * beat_div                           # no further than this from its note
    skip_syl, skip_note = 1.0 * beat_div, 0.02 * beat_div
    INF = float("inf")
    cost = [[INF] * (k + 1) for _ in range(n + 1)]
    move = [[0] * (k + 1) for _ in range(n + 1)]
    for j in range(k + 1):
        cost[0][j] = j * skip_note
    for i in range(1, n + 1):
        cost[i][0] = i * skip_syl
        move[i][0] = 1
        pos = syl[i - 1][0]
        lo = bisect.bisect_left(starts, pos - 8 * beat_div)   # only notes near it can match
        for j in range(1, k + 1):
            best, how = cost[i - 1][j] + skip_syl, 1                     # leave the syllable out
            if cost[i][j - 1] + skip_note < best:
                best, how = cost[i][j - 1] + skip_note, 2                # a note without a syllable
            d = abs(starts[j - 1] - pos)
            if j - 1 >= lo and d <= far and cost[i - 1][j - 1] + d < best:
                best, how = cost[i - 1][j - 1] + d, 3                    # this syllable on this note
            cost[i][j], move[i][j] = best, how
    out: dict[int, tuple[str, str]] = {}
    i, j = n, k
    while i > 0 and j > 0:
        how = move[i][j]
        if how == 3:
            out[j - 1] = (syl[i - 1][1], syl[i - 1][2])
            i, j = i - 1, j - 1
        elif how == 1:
            i -= 1
        else:
            j -= 1
    return out


def _harmony_with_offset(chord: str, offset: int) -> str:
    h = harmony_xml(chord)
    if h and offset:
        h = h.replace("</harmony>", f"<offset>{offset}</offset></harmony>")
    return h


def _note_xml(pc: Piece, names: list[str], shift: int, lyric: tuple[str, str] | None, where: tuple[str, str] = ("", ""),
              slash: bool = False, tab: tuple[int, int] | None = None) -> str:
    """One piece: a rest, a note, or a chord (several <note>s, the later ones marked <chord/>)."""
    trip = pc.triplet != ""
    if trip:
        kind, dots = TRIPLET_VALUES.get(pc.length, "eighth"), 0
    else:
        kind, dots = VALUES.get(pc.length, ("16th", 0))
    pitches = [None] if pc.pitch is None else sorted(pc.pitch)
    out = []
    for i, p in enumerate(pitches):
        body = ["<note>"]
        if i:
            body.append("<chord/>")
        body.append("<rest/>" if p is None else pitch_xml(p if slash else p + shift, names))
        body.append(f"<duration>{pc.length}</duration>")
        if pc.tie_stop:
            body.append('<tie type="stop"/>')
        if pc.tie_start:
            body.append('<tie type="start"/>')
        body.append(where[0])                      # <voice>
        body.append(f"<type>{kind}</type>" + "<dot/>" * dots)
        if trip:
            body.append("<time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification>")
        if slash and p is not None:
            body.append("<notehead>slash</notehead>")
        body.append(where[1])                      # <staff> (after the notehead, as MusicXML wants)
        notations = []
        if pc.tie_stop:
            notations.append('<tied type="stop"/>')
        if pc.tie_start:
            notations.append('<tied type="start"/>')
        if i == 0 and pc.triplet in ("start", "only"):
            notations.append('<tuplet type="start" bracket="yes"/>')
        if i == 0 and pc.triplet in ("stop", "only"):
            notations.append('<tuplet type="stop"/>')
        if tab and p is not None:
            notations.append(f"<technical><string>{tab[0]}</string><fret>{tab[1]}</fret></technical>")
        if notations:
            body.append("<notations>" + "".join(notations) + "</notations>")
        if i == 0 and lyric and p is not None:
            text, syllabic = lyric
            body.append(f'<lyric number="1"><syllabic>{syllabic}</syllabic><text>{escape(text)}</text></lyric>')
        body.append("</note>")
        out.append("".join(body))
    return "".join(out)


# --- one stem's score ---------------------------------------------------------------------------
def score_for(slug: str, stem: str, *, simplify: int = 1, transpose: int = 0, metre: str | None = None) -> dict:
    """A stem's score: {"musicxml", "first_beat", "beat_ticks", "beats", ...}."""
    from . import notes as note_store

    kind = library.kind_of(stem)
    if kind not in STEMS:
        raise ValueError(f"No score for {library.spoken(stem)} (vocals, piano, guitar and bass have one).")
    d = library.song_dir(slug)
    try:
        analysis = json.loads((d / "analysis.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ValueError("Analyse the song first (the score needs its beats).") from e
    grid = (analysis.get("metres") or {}).get(metre or "") or analysis
    label = metre if metre in (analysis.get("metres") or {}) else analysis.get("metre") or \
        analysis.get("tempo", {}).get("time_signature", "4/4")
    beats_per_bar = int(grid.get("tempo", {}).get("beats_per_bar") or 4)
    m = metre_of(label, beats_per_bar)
    data = note_store.read(slug, stem)
    if not data or not data.get("notes"):
        raise ValueError(f"Find the {library.spoken(stem)} notes first (in the piano roll).")
    offset = float(data.get("start", 0.0))      # an excerpt run starts later in the song
    raw = [[n[0] + offset, n[1] + offset, n[2] + transpose, n[3] if len(n) > 3 else 0.8] for n in data["notes"]]

    bm = BeatMap(grid["beats"])
    downbeats = grid.get("downbeats") or grid["beats"][:1]
    d0 = int(round(bm.beat(downbeats[0])))                  # bar 1 starts here (as in the app's ruler)
    first_note_beat = int(np.floor(bm.beat(min(n[0] for n in raw))))
    first_beat = d0 - m.beats * max(0, -((first_note_beat - d0) // m.beats))   # whole bars before bar 1 if needed

    if stem in ("bass", "vocals"):
        top = 55 + transpose if stem == "bass" else None      # bass: G3 (sounding) and below, when simplified
        line = quantise(raw, bm, m, simplify, first_beat, top=top)
        events = [(a, z, (p,)) for a, z, p in line]
        if not events:
            raise ValueError(f"No {stem} notes left to write (try a less simplified rhythm).")
        if stem == "bass":
            staves = [Staff(events, clef="bass", shift=12, tab=bass_tab([p for _, _, p in line]))]
        else:
            median = float(np.median([p for _, _, p in line]))
            lyrics = [((bm.beat(t) - first_beat) * m.beat_div, text, kind) for t, text, kind in sung_syllables(slug)]
            lyric_at = align_lyrics([a for a, _, _ in events], [(int(round(p)), t, k) for p, t, k in lyrics], m.beat_div)
            staves = [Staff(events, clef="treble", shift=12 if median < 60 else 0, lyrics=lyric_at)]
    elif kind == "piano":
        right, left = piano_hands(snap_notes(raw, bm, m, simplify, first_beat), m, simplify)
        if not right and not left:
            raise ValueError("No piano notes left to write (try a less simplified rhythm).")
        staves = [Staff(right, clef="treble"), Staff(left, clef="bass")]
    else:  # guitar
        slashes = guitar_slashes(snap_notes(raw, bm, m, simplify, first_beat), m, simplify)
        if not slashes:
            raise ValueError("No guitar notes to take the rhythm from.")
        staves = [Staff(slashes, clef="treble", slash=True)]

    last = max(z for st in staves for _, z, _ in st.events) if any(st.events for st in staves) else m.bar_div
    n_bars = max(1, -(-last // m.bar_div))
    key = analysis.get("key", {}).get("name")
    key_shown = music.transpose_key(key, transpose) if key else None
    flats = music.uses_flats(key_shown)
    chords = []
    for c in (analysis.get("chords") or {}).get("segments", []):
        if c.get("chord") in (None, "", "N"):
            continue
        pos = round(bm.beat(float(c["start"])) - first_beat) * m.beat_div   # chords change on beats
        if 0 <= pos < n_bars * m.bar_div:
            chords.append((pos, music.transpose_chord(c["chord"], transpose, flats)))
    title = json.loads((d / "project.json").read_text(encoding="utf-8")).get("title", slug) \
        if (d / "project.json").is_file() else slug
    bpm = float(grid.get("tempo", {}).get("bpm") or analysis.get("tempo", {}).get("bpm") or 90)
    first_number = 1 - (d0 - first_beat) // m.beats
    part_name = {"bass": "Bass (5-string)", "vocals": "Vocals", "piano": "Piano", "guitar": "Guitar"}.get(
        stem, library.spoken(stem).removeprefix("keys ").capitalize())
    xml = build(staves, m, n_bars, key=key_shown, chords=chords, title=title, part_name=part_name,
                bpm=bpm, first_number=first_number)
    return {
        "musicxml": xml,
        "stem": stem,
        "engine": data.get("engine", "basic_pitch"),
        "metre": m.label,
        "key": key_shown,
        "simplify": simplify,
        "bars": n_bars,
        "first_bar": first_number,
        "first_beat": first_beat,                   # grid beat where the first bar starts
        "beats_per_bar": m.beats,
        "beat_ticks": TICKS_PER_QUARTER * m.beat_div // DIV,   # alphaTab ticks per beat
        "beats": [round(float(t), 3) for t in bm.times],       # song times of beats, from grid beat -offset
        "beats_offset": bm.offset,
        "has_tab": stem == "bass",
    }
