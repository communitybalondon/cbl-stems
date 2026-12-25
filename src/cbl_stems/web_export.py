"""Export for web: a song as a small folder that the web version plays, with no engine behind it.

    <songs folder>/web/          the whole website: upload this folder's contents once...
      index.html, assets/, ...   the player (built from ui/ with `npm run build`, kept in web_player/)
      songs.php                  lists the songs folder on the web server
      songs/songs.json           the same list, for servers without PHP
      songs/<slug>/              ...and after that, only the folder of each new song
        summary.json             the song's line in the list (title, key, BPM, lyrics for the search)
        song.json                beats, chords, chord chart, which notes there are
        audio/<track>.mp3        128 kbps
        notes/<track>.json       the piano roll's notes
        scores/<track>.json      sheet music, MIDI and chord charts in every key the player offers,
        charts.json              made here because the website can't (gzip + base64 inside JSON,
                                 so any web server can deliver them)
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import json
import os
import re
import shutil
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

import soundfile as sf

from . import __version__, library, paths

FORMAT = 1
KBPS = 128
KEYS = range(-6, 7)              # the player's key changes
CAPOS = range(0, 8)
RHYTHMS = (0, 1, 2)              # Detailed, Simple, Very simple
SCORE_KINDS = ("vocals", "piano", "guitar", "bass")
PLAYER_DIR = Path(__file__).parent / "web_player"
APP_DIR = Path(__file__).parent / "web"
SHARED = ("icon-32.png", "icon-192.png", "icon-512.png", "manifest.webmanifest", "alphatab", "fonts-licence")

SONGS_PHP = """<?php
// Lists the songs in songs/ (the folders made by CBL Stems, "Export for web").
header('Content-Type: application/json; charset=utf-8');
header('Cache-Control: no-store');
$songs = array();
foreach (glob(__DIR__ . '/songs/*/summary.json') as $file) {
    $song = json_decode(file_get_contents($file), true);
    if (is_array($song)) $songs[] = $song;
}
echo json_encode($songs);
"""


class Cancelled(Exception):
    pass


def web_dir() -> Path:
    return paths.app_home() / "web"


def web_name(slug: str) -> str:
    """The song's folder on the website: plain letters only, as accents often break on upload."""
    plain = unicodedata.normalize("NFKD", slug).encode("ascii", "ignore").decode().lower()
    plain = re.sub(r"-{2,}", "-", re.sub(r"[^a-z0-9]+", "-", plain)).strip("-")
    return plain or "song-" + hashlib.sha256(slug.encode()).hexdigest()[:8]


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def _write_packed(path: Path, data) -> None:
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
    _write_json(path, {"gz": base64.b64encode(gzip.compress(raw, 9, mtime=0)).decode()})


def write_mp3(src: Path, dst: Path, progress: Callable[[float], None] = lambda f: None,
              should_cancel: Callable[[], bool] = lambda: False) -> int:
    """A stem as a 128 kbps MP3. Returns its length in samples: MP3 adds a little silence, which the
    player takes off again."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    with sf.SoundFile(str(src)) as a:
        # libsndfile's 0..1 "compression" covers MP3's 320..32 kbps
        with sf.SoundFile(str(dst), "w", a.samplerate, a.channels, format="MP3", subtype="MPEG_LAYER_III",
                          bitrate_mode="CONSTANT", compression_level=(320 - KBPS) / (320 - 32)) as out:
            done = 0
            while len(block := a.read(a.samplerate * 5, dtype="float32", always_2d=True)):
                if should_cancel():
                    raise Cancelled()
                out.write(block)
                done += len(block)
                progress(done / max(1, a.frames))
        return a.frames


def tracks_for(slug: str, run: str, mixer: dict | None) -> tuple[dict, list[str]]:
    info = library.run_info(slug, run)
    return info, library.playing_tracks(info, mixer)


def check(slug: str, run: str, mixer: dict | None = None) -> dict:
    """What a package would hold (shown before exporting)."""
    from . import cifra, notes

    _, tracks = tracks_for(slug, run, mixer)
    pitched = notes.pitched_stems(tracks)
    found = notes.found_engines(slug)
    return {"tracks": tracks, "notes": [t for t in pitched if t in found], "no_notes": [t for t in pitched if t not in found],
            "analysed": library.read_analysis(library.song_dir(slug)) is not None, "lyrics": cifra.read(slug) is not None,
            "folder": str(web_dir()), "name": web_name(slug)}


def _scores(slug: str, track: str, metre: str | None, should_cancel) -> dict:
    from . import score

    out: dict = {}
    for simplify in RHYTHMS:
        for key in KEYS:
            if should_cancel():
                raise Cancelled()
            try:
                out[f"{simplify}|{key}"] = score.score_for(slug, track, simplify=simplify, transpose=key, metre=metre)
            except ValueError as e:
                out[f"{simplify}|{key}"] = {"error": str(e)}
    return out


def _midi(data: dict, analysis: dict | None, title: str, track: str) -> dict:
    from . import notes as nt

    shift = float(data.get("start", 0.0))
    song = [[n[0] + shift, n[1] + shift, n[2], n[3]] for n in data["notes"]]
    bpm = ((analysis or {}).get("tempo") or {}).get("bpm")
    return {str(k): base64.b64encode(nt.to_midi(song, bpm=bpm, transpose=k, name=f"{title} - {library.spoken(track)}",
                                               program=nt.GM_PROGRAMS.get(track, 0))).decode() for k in KEYS}


def _for_web(analysis: dict | None, metre: str | None) -> dict | None:
    """The analysis with only what's used: the chosen chords and time signature."""
    if not analysis:
        return None
    out = {k: v for k, v in analysis.items() if k not in ("chord_sets", "metres")}
    chosen = metre if metre in (analysis.get("metres") or {}) else analysis.get("metre")
    if chosen and chosen in (analysis.get("metres") or {}):
        out["metres"] = {chosen: analysis["metres"][chosen]}
        out["metre"] = chosen
    return out


RUN_FIELDS = ("name", "model_id", "model_name", "excerpt", "start", "stems", "sample_rate", "gain_db", "audio_seconds")


def export_web(slug: str, run: str, *, mixer: dict | None = None, transpose: int = 0, capo: int = 0,
               metre: str | None = None, progress: Callable[[float], None] = lambda f: None,
               should_cancel: Callable[[], bool] = lambda: False, log: Callable[[str], None] = print) -> dict:
    """Write web/songs/<slug>/ and refresh the website around it. transpose and capo: where the
    song opens (the team can change both). Returns {"folder", "song_folder", "mb"}."""
    from . import cifra, notes
    from . import lyrics as ly

    if not (PLAYER_DIR / "index.html").is_file():
        raise RuntimeError("The web player hasn't been built (npm run build in the ui folder).")
    if not -6 <= transpose <= 6:
        raise ValueError("The key change must be within 6 semitones.")
    folder = library.song_dir(slug)
    info, tracks = tracks_for(slug, run, mixer)
    details = library.song_details(slug)
    analysis = library.read_analysis(folder)
    stamp = str(int(time.time()))    # in the audio addresses, so browsers fetch a new export
    songs = web_dir() / "songs"
    songs.mkdir(parents=True, exist_ok=True)
    name = web_name(slug)
    part = songs / f".{name}.part"
    shutil.rmtree(part, ignore_errors=True)
    try:
        # --- audio: nearly all of the time ---
        log("Making the MP3s")
        done = dict.fromkeys(tracks, 0.0)
        lock = threading.Lock()

        def one(track: str) -> tuple[str, int]:
            def step(f: float) -> None:
                with lock:
                    done[track] = f
                    progress(0.9 * sum(done.values()) / len(done))

            return track, write_mp3(library.stem_file(slug, run, track), part / "audio" / f"{track}.mp3", step, should_cancel)

        with ThreadPoolExecutor(max(1, min(len(tracks), (os.cpu_count() or 2) - 1, 6))) as ex:
            samples = dict(ex.map(one, tracks))

        # --- notes, scores, chord charts ---
        log("Writing the notes, scores and chords")
        engines: dict[str, str] = {}
        for i, track in enumerate(tracks):
            engine = notes.shown_engine(slug, track) if track in notes.pitched_stems(tracks) else None
            data = notes.read(slug, track, engine) if engine else None
            if data:
                engines[track] = engine
                _write_json(part / "notes" / f"{track}.json", data)
                pack = {"midi": _midi(data, analysis, details["title"], track)}
                if analysis and library.kind_of(track) in SCORE_KINDS:
                    pack["scores"] = _scores(slug, track, metre, should_cancel)
                _write_packed(part / "scores" / f"{track}.json", pack)
            progress(0.9 + 0.08 * (i + 1) / len(tracks))
        chart = cifra.read(slug)
        if chart:
            _write_packed(part / "charts.json", {f"{k}|{c}": {"text": cifra.render_text(chart, k, c), "html": cifra.render_html(chart, k, c)}
                                                 for k in KEYS for c in CAPOS})

        from .note_engines import ENGINES

        split = [g for g in (mixer or {}).get("split") or [] if g in info["splits"]]
        web_run = {k: info[k] for k in RUN_FIELDS if k in info}
        web_run["splits"] = {g: {k: v for k, v in info["splits"][g].items() if k != "looked_for"} for g in split}
        shown = _for_web(analysis, metre)
        _write_json(part / "song.json", {
            "format": FORMAT, "exported": stamp, "app": __version__,
            "samples": samples,
            "song": {"slug": name, "title": details["title"], "duration": details["duration"], "runs": [web_run], "run": run,
                     "project": {"title": details["title"], "run": run, "mixer": {"master_db": 0, "stems": {}, "split": split},
                                 "ui": {"transpose": transpose, "capo": capo, "metre": (shown or {}).get("metre")}},
                     "analysis_full": shown},
            "notes": {"engines": engines, "pitched": notes.pitched_stems(tracks),
                      "names": {e: ENGINES[e]["name"] for e in set(engines.values()) if e in ENGINES}},
            "cifra": {"cifra": chart, "language": (ly.read(slug) or {}).get("language")},
        })
        tempo = ((shown or {}).get("metres") or {}).get((shown or {}).get("metre") or "", {}).get("tempo") or (shown or {}).get("tempo") or {}
        _write_json(part / "summary.json", {
            "slug": name, "title": details["title"], "duration": info.get("audio_seconds") or details["duration"], "exported": stamp,
            "stems": len(tracks), "bpm": tempo.get("bpm"), "steady": tempo.get("steady"), "time_signature": tempo.get("time_signature"),
            "key": ((shown or {}).get("key") or {}).get("name"), "transpose": transpose, "lyrics": library.lyric_lines(folder),
        })
        if should_cancel():
            raise Cancelled()
        final = songs / name
        if final.exists():
            shutil.rmtree(final)
        part.replace(final)
    finally:
        shutil.rmtree(part, ignore_errors=True)
    refresh_site()
    progress(1.0)
    mb = sum(p.stat().st_size for p in final.rglob("*") if p.is_file()) / 1e6
    return {"folder": str(web_dir()), "song_folder": str(final), "mb": round(mb, 1)}


def refresh_site() -> None:
    """The player's own files (from this version of the app) and the song list."""
    site = web_dir()
    site.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(site / "assets", ignore_errors=True)
    shutil.copytree(PLAYER_DIR, site, dirs_exist_ok=True)
    for name in SHARED:     # the same files as the app's: not kept twice in the app
        src = APP_DIR / name
        if src.is_dir():
            shutil.copytree(src, site / name, dirs_exist_ok=True)
        elif src.is_file():
            shutil.copy2(src, site / name)
    (site / "songs.php").write_text(SONGS_PHP, encoding="utf-8")
    _write_json(site / "songs" / "songs.json", exported_songs())


def exported_songs() -> list[dict]:
    out = []
    for p in sorted((web_dir() / "songs").glob("*/summary.json")):
        if p.parent.name.startswith("."):
            continue
        try:
            out.append(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            continue
    return out
