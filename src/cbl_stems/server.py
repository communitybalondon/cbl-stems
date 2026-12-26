"""The local web server: the browser app talks to the engine through /api/...

Started by `cbl-stems app`. It listens on 127.0.0.1 only, so nothing outside
this computer can reach it.
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import platform
import socket
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from pathlib import Path

import numpy as np
import soundfile as sf
from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict

from . import __version__, export, library, paths
from .jobs import JobManager

WEB_DIR = Path(__file__).parent / "web"     # the built browser app (committed to git)
DEFAULT_PORT = 8765
RESTART_EXIT_CODE = 3  # the packaged app's launcher starts the engine again on this


class PageWatch:
    """Counts the app's open windows/tabs (each keeps /api/events open).

    In the packaged app, closing the last one quits CBL Stems: after GRACE seconds
    (so reloading a page doesn't count), and only once no job is queued or running
    (closing the window never cuts a separation short). Nothing happens before the
    first page has opened, so a slow browser start can't stop it."""

    GRACE = 10.0

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.open = 0
        self.seen = False
        self.closed_at: float | None = None
        # One page is "active" (the newest one to open, or the one that pressed "Use it here");
        # the others say CBL Stems is open in another window, so two players never run at once.
        self.active: str | None = None
        self.known: set[str] = set()
        self.version = 0

    def opened(self, page: str = "") -> None:
        with self._lock:
            self.open += 1
            self.seen = True
            self.closed_at = None
            if page and page not in self.known:  # a new page (not a reconnect) takes over
                self.known.add(page)
                self.active = page
                self.version += 1

    def claim(self, page: str) -> None:
        with self._lock:
            self.known.add(page)
            self.active = page
            self.version += 1

    def closed(self, now: float) -> None:
        with self._lock:
            self.open = max(0, self.open - 1)
            if self.open == 0:
                self.closed_at = now

    def should_quit(self, now: float, busy: bool) -> bool:
        with self._lock:
            return (self.seen and self.open == 0 and self.closed_at is not None and not busy
                    and now - self.closed_at >= self.GRACE)


class Strict(BaseModel):
    # Unknown fields are an error, so a browser page and an engine from different
    # versions fail loudly instead of quietly doing something else.
    model_config = ConfigDict(extra="forbid")


class JobRequest(Strict):
    slugs: list[str]
    kind: str = "separate"      # or "analyse", "chords" (trained chord finders only), "lyrics", "notes" (stems = which ones),
                                # "split" (stems = the group: ["guitar"] or ["keys"])
    model_id: str | None = None
    language: str | None = None  # lyrics only
    device: str | None = None    # None = the device chosen in Settings
    stems: list[str] | None = None
    engine: str | None = None    # notes only: which note engine (note_engines.py; default: each stem's own)
    run: str | None = None       # split only: which separation
    find_notes: bool = False     # separate only: find every track's notes after the chords
    look_for: list[str] | None = None   # split only: which instruments (split.py; default all)


class FileRef(Strict):
    file: str | None = None      # uploaded (or fetched config) file name
    url: str | None = None       # download link


class AddModelRequest(Strict):
    token: str
    name: str
    architecture: str
    config: FileRef
    checkpoint: FileRef
    trusted_pickle: bool = False
    license: str = ""
    notes: str = ""


class ConfigLink(Strict):
    token: str | None = None
    url: str


class DefaultModel(Strict):
    model_id: str


class SettingsChange(Strict):
    device: str | None = None
    library: str | None = None        # packaged app: songs folder, used after a restart
    welcome_done: bool | None = None
    app_window: bool | None = None    # packaged app: its own window (used from the next start)
    keep_tone: bool | None = None     # player: formant compensation on key changes
    hq_pitch: bool | None = None      # key changes also rendered with Rubber Band (pitch_hq.py)
    drums_keep_pitch: bool | None = None  # player: key changes skip the drums


class PitchRequest(Strict):
    semitones: int
    formant: bool = True
    skip: list[str] = []        # stems left at their own pitch (the drums, with "Drums keep pitch")
    tracks: list[str] | None = None   # what the player plays (default: the separation's stems)


class HfToken(Strict):
    token: str


class NoteEngineChoice(Strict):
    engine: str


class ChordEngineChoice(Strict):
    engine: str


class QuitRequest(Strict):
    restart: bool = False


class PageClaim(Strict):
    page: str


class ExportRequest(Strict):
    run: str
    kind: str                   # "stems" or "mix"
    stems: list[str] | None = None
    mixer: dict | None = None
    format: str = "wav"
    start: float = 0.0
    end: float | None = None
    semitones: float = 0       # key change
    speed: float = 1.0         # speed change, pitch kept


class WebExportRequest(Strict):
    run: str
    mixer: dict | None = None   # only which stems are shown split
    transpose: int = 0          # the key the song opens in on the website
    capo: int = 0
    metre: str | None = None


class LyricsRequest(Strict):
    text: str


class CifraSave(Strict):
    blocks: list[dict]


class LineEdit(Strict):
    chordpro: str        # e.g. "Can[C]tai que o Sal[G]vador", chords as shown on screen
    transpose: int = 0   # what the screen was showing (so the chords can be stored in the original key)
    capo: int = 0


class RevealRequest(Strict):
    file: str


def code_fingerprint() -> str:
    """Changes whenever the app's files change on disk (e.g. after `git pull`).

    The engine compares this with the fingerprint from when it started: if they
    differ, the browser shows "restart the app", because Python keeps running the
    old code until it's restarted, while the page is already the new one.
    """
    import hashlib

    pkg = Path(__file__).parent
    h = hashlib.sha256()
    for p in sorted([*pkg.rglob("*.py"), WEB_DIR / "index.html"]):
        if p.is_file():
            st = p.stat()
            h.update(f"{p.relative_to(pkg)}:{st.st_size}:{st.st_mtime_ns}".encode())
    return h.hexdigest()[:16]


def beats_checkpoint_installed() -> bool:
    from . import paths

    return (paths.models_dir() / "beat-this" / "final0.ckpt").is_file()


def _not_found(e: Exception) -> HTTPException:
    return HTTPException(status_code=404, detail=str(e).strip("'\""))


def create_app(jobs: JobManager | None = None) -> FastAPI:
    app = FastAPI(title="CBL Stems", version=__version__)
    app.state.jobs = jobs or JobManager()
    app.state.pages = PageWatch()
    from . import updates

    app.state.updater = updates.Updater()
    app.state.updater.start_background_checks()  # only in the packaged app with a release key
    started_fingerprint = code_fingerprint()
    cache: dict = {}

    # --- engine info --------------------------------------------------------
    @app.get("/api/info")
    def info():
        if "devices" not in cache:  # importing PyTorch takes a moment; do it once
            from . import devices

            names = devices.available()
            cache["devices"] = [{"id": n, "name": devices.describe(devices.pick(n))} for n in names]
            import torch

            cache["torch"] = torch.__version__
        from . import registry

        reg = registry.load()
        from . import settings

        models = [{
            "id": m.id, "name": m.name, "stems": m.stems, "installed": m.is_installed(),
            "size_mb": m.size_mb, "license": m.license, "architecture": m.architecture,
            "can_download": bool(m.checkpoint.urls and m.config.urls),
        } for m in reg.models.values()]
        return {
            "version": __version__, "torch": cache["torch"], "platform": platform.platform(),
            "devices": cache["devices"], "auto_device": cache["devices"][0]["id"],
            "default_model": reg.default_id, "models": models, "device_setting": settings.load()["device"],
            "library": str(library.library_dir()),
            "data_folder": str(paths.app_home()), "models_folder": str(paths.models_dir()),
            "packaged": paths.packaged(), "settings": settings.load(),
            "logs_folder": os.environ.get("CBL_STEMS_LOGS", ""),
            "beat_model_installed": beats_checkpoint_installed(),
            "restart_needed": code_fingerprint() != started_fingerprint,
        }

    # --- library ------------------------------------------------------------
    @app.get("/api/songs")
    def songs():
        return library.list_songs()

    @app.post("/api/songs")
    def import_song(file: UploadFile):
        name = Path(file.filename or "song").name
        if Path(name).suffix.lower() not in library.IMPORT_EXTENSIONS:
            raise HTTPException(400, f"{name}: unsupported file type. Use WAV, FLAC, MP3, M4A or a video file.")
        # Stream the upload to a temp file next to the library, then move it in.
        fd, tmp = tempfile.mkstemp(dir=library.library_dir(), prefix=".upload-")
        try:
            with os.fdopen(fd, "wb") as out:
                while block := file.file.read(1024 * 1024):
                    out.write(block)
            slug = library.import_file(Path(tmp), name, move=True)
        except ValueError as e:
            raise HTTPException(400, str(e))
        finally:
            Path(tmp).unlink(missing_ok=True)
        return library.song_details(slug)

    @app.get("/api/songs/{slug}")
    def song(slug: str):
        try:
            return library.song_details(slug)
        except KeyError as e:
            raise _not_found(e)

    @app.get("/api/search")
    def search_songs(q: str = ""):
        return library.search(q)

    @app.put("/api/songs/{slug}/project")
    def save_project(slug: str, changes: dict):
        try:
            return library.update_project(slug, changes)
        except KeyError as e:
            raise _not_found(e)
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.delete("/api/songs/{slug}")
    def remove(slug: str):
        if app.state.jobs.active_for(slug):
            raise HTTPException(409, "This song is being separated. Cancel the job first.")
        try:
            moved = library.remove_song(slug)
        except KeyError as e:
            raise _not_found(e)
        return {"moved_to": str(moved)}

    # --- audio --------------------------------------------------------------
    @app.get("/api/songs/{slug}/runs/{run}/{stem}.flac")
    def stem_flac(slug: str, run: str, stem: str):
        try:
            return FileResponse(library.stem_file(slug, run, stem), media_type="audio/flac")
        except KeyError as e:
            raise _not_found(e)

    @app.get("/api/songs/{slug}/runs/{run}/{stem}.wav")
    def stem_wav(slug: str, run: str, stem: str):
        """Fallback for browsers that can't decode FLAC: 32-bit float WAV (bigger, same quality)."""
        try:
            path = library.stem_file(slug, run, stem)
        except KeyError as e:
            raise _not_found(e)
        data, sr = sf.read(str(path), dtype="float32", always_2d=True)
        buf = io.BytesIO()
        sf.write(buf, data.astype(np.float32), sr, format="WAV", subtype="FLOAT")
        return Response(buf.getvalue(), media_type="audio/wav")

    # --- separation jobs ----------------------------------------------------
    @app.get("/api/jobs")
    def list_jobs():
        return app.state.jobs.snapshot()

    @app.post("/api/jobs")
    def add_jobs(req: JobRequest):
        from . import registry, settings

        added = []
        device = req.device or settings.load()["device"]
        model_id = req.model_id
        if req.kind == "separate":
            # Resolve the default now, and fetch the model first if it isn't downloaded:
            # the separation waits for the download.
            try:
                model = registry.load().get(req.model_id)
            except KeyError as e:
                raise _not_found(e)
            model_id = model.id
            if not model.is_installed():
                if not (model.checkpoint.urls and model.config.urls):
                    raise HTTPException(400, f"{model.name} has no download link. Add its files on the Models screen.")
                app.state.jobs.submit_model("download", model.id, model.name)
        payload = {"find_notes": True} if req.kind == "separate" and req.find_notes else None
        if req.kind == "notes" and req.engine:
            from . import note_engines

            if req.engine not in note_engines.ENGINES:
                raise HTTPException(400, f"Unknown note engine '{req.engine}'.")
            payload = {"engine": req.engine}
        if req.kind == "split":
            from . import split

            try:
                if not req.stems or len(req.stems) != 1 or not req.run or len(req.slugs) != 1:
                    raise ValueError("Splitting needs one song, its separation and one group.")
                split.models_for(req.stems[0], req.look_for)
                library.run_info(req.slugs[0], req.run)
            except KeyError as e:
                raise _not_found(e)
            except ValueError as e:
                raise HTTPException(400, str(e))
            payload = {"run": req.run, "look_for": req.look_for}
        for slug in req.slugs:
            if app.state.jobs.active_for(slug):
                continue  # already queued or running
            try:
                added.append(app.state.jobs.submit(slug, model_id, device, req.stems, kind=req.kind,
                                                   language=req.language, payload=payload).id)
            except KeyError as e:
                raise _not_found(e)
            except ValueError as e:
                raise HTTPException(400, str(e))
        return {"added": added}

    @app.get("/api/split-models")
    def split_models():
        """The models that split a stem further: which are on this computer, and their size."""
        from . import split

        return {"installed": [m for m in split.MODELS if split.is_installed(m)], "size_mb": split.MODEL_MB}

    # --- models (the Models screen) -----------------------------------------
    from . import model_manager

    @app.get("/api/models")
    def models():
        return model_manager.model_list()

    @app.post("/api/models/{model_id}/download")
    def download_model(model_id: str):
        from . import registry

        try:
            model = registry.load().get(model_id)
        except KeyError as e:
            raise _not_found(e)
        if not (model.checkpoint.urls and model.config.urls):
            raise HTTPException(400, f"{model.name} has no download link.")
        return {"job": app.state.jobs.submit_model("download", model.id, model.name).id}

    @app.post("/api/models/{model_id}/verify")
    def verify_model(model_id: str):
        try:
            return model_manager.verify(model_id)
        except KeyError as e:
            raise _not_found(e)

    @app.delete("/api/models/{model_id}")
    def delete_model(model_id: str):
        busy = app.state.jobs.model_busy(model_id)
        if busy:
            raise HTTPException(409, f"This model is in use ({busy.kind}: {busy.title}). Wait or cancel that first.")
        try:
            return model_manager.delete(model_id)
        except KeyError as e:
            raise _not_found(e)

    @app.put("/api/models/default")
    def set_default_model(req: DefaultModel):
        from . import registry

        try:
            registry.load().get(req.model_id)
        except KeyError as e:
            raise _not_found(e)
        registry.set_default(req.model_id)
        return model_manager.model_list()

    @app.post("/api/models/upload")
    def upload_model_file(file: UploadFile, token: str | None = None):
        """One model file (.yaml or weights) for "Add a model"; returns what it is."""
        token = token or model_manager.new_token()
        try:
            kind = model_manager.kind_of(file.filename or "")
            path = model_manager.save_upload(token, file.filename or "", file.file)
            out = {"token": token, "kind": kind, "file": path.name, "size_mb": round(path.stat().st_size / 1e6, 1)}
            if kind == "config":
                out.update(model_manager.inspect_config(path))
            return out
        except ValueError as e:
            raise HTTPException(400, str(e))

    # --- note engines that need Hugging Face access (MuScriptor) ---
    @app.get("/api/note-engines")
    def note_engines_info():
        from . import note_engines as ne

        return {"engines": ne.gated_info(), "conditions": ne.MUSCRIPTOR_CONDITIONS, **ne.hf_status()}

    @app.post("/api/note-engines/file")
    def note_engine_file(file: UploadFile, accepted: bool = False):
        """MuScriptor's weights from a file (e.g. the church's shared copy); the person accepts
        its conditions first. Which size it is comes from its checksum."""
        from . import note_engines as ne

        if not accepted:
            raise HTTPException(400, "Accept MuScriptor's conditions first.")
        try:
            size = ne.add_muscriptor_file(file.file, file.filename or "")
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return {"added": f"muscriptor-{size}", "engines": ne.gated_info()}

    @app.post("/api/hf-token")
    def hf_token(req: HfToken):
        from . import note_engines as ne

        try:
            return ne.save_hf_token(req.token)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        except OSError as e:
            raise HTTPException(400, f"Couldn't reach Hugging Face ({e}).") from e

    @app.post("/api/models/config-link")
    def config_from_link(req: ConfigLink):
        token = req.token or model_manager.new_token()
        try:
            return {"token": token, "kind": "config", **model_manager.fetch_config(token, req.url)}
        except ValueError as e:
            raise HTTPException(400, str(e))
        except OSError as e:
            raise HTTPException(400, f"Couldn't download that link: {e}")

    @app.post("/api/models")
    def add_model(req: AddModelRequest):
        payload = req.model_dump()
        if not req.name.strip():
            raise HTTPException(400, "Give the model a name.")
        if not (req.checkpoint.file or req.checkpoint.url):
            raise HTTPException(400, "Add the model file (or its link).")
        return {"job": app.state.jobs.submit_model("add_model", None, f"Adding {req.name.strip()}", payload).id}

    @app.delete("/api/models/upload/{token}")
    def discard_upload(token: str):
        try:
            model_manager.discard_upload(token)
        except ValueError as e:
            raise HTTPException(400, str(e))
        return {"ok": True}

    @app.get("/api/settings")
    def get_settings():
        from . import settings

        return settings.load()

    @app.put("/api/settings")
    def put_settings(req: SettingsChange):
        from . import devices, settings

        changes = req.model_dump(exclude_none=True)
        if "device" in changes and changes["device"] not in devices.CHOICES:
            raise HTTPException(400, f"Unknown device '{changes['device']}'")
        if "library" in changes:
            if not paths.packaged():
                raise HTTPException(400, "The songs folder is chosen when starting (CBL_STEMS_HOME) when run from Terminal.")
            folder = Path(changes["library"].strip()).expanduser()
            if not folder.is_absolute():
                raise HTTPException(400, "Give the full path of the folder (e.g. /Users/you/Documents/CBL Stems).")
            try:
                folder.mkdir(parents=True, exist_ok=True)
                probe = folder / ".cbl-stems-write-test"
                probe.write_text("ok")
                probe.unlink()
            except OSError as e:
                raise HTTPException(400, f"Can't use that folder: {e}")
            changes["library"] = str(folder)
        return settings.save(changes)

    # --- quit / restart (the app's Quit button; restart after changing the songs folder) ---
    @app.post("/api/quit")
    def quit_app(req: QuitRequest):
        if req.restart and not paths.packaged():
            raise HTTPException(400, "Restart only works in the CBL Stems app. In Terminal, press Ctrl+C and start it again.")
        app.state.exit_code = RESTART_EXIT_CODE if req.restart else 0
        server = getattr(app.state, "uvicorn_server", None)
        if server is not None:
            threading.Timer(0.3, lambda: setattr(server, "should_exit", True)).start()
        return {"ok": True}

    # --- updates (the packaged app: see updates.py) ---
    @app.get("/api/update")
    def update_status():
        return app.state.updater.status()

    @app.post("/api/update/check")
    def update_check():
        return app.state.updater.check()

    @app.post("/api/update/install")
    def update_install():
        from .updates import UpdateError

        try:
            return app.state.updater.install()
        except UpdateError as e:
            raise HTTPException(400, str(e)) from e

    @app.post("/api/update/seen")
    def update_seen():
        app.state.updater.mark_seen()  # "Updated to X: what's new" was read
        return app.state.updater.status()

    @app.post("/api/update/forget-failed")
    def update_forget_failed():
        app.state.updater.forget_failed()
        return app.state.updater.status()

    @app.delete("/api/jobs/{job_id}")
    def cancel_job(job_id: int):
        return {"cancelled": app.state.jobs.cancel(job_id)}

    @app.get("/api/pages")
    def open_pages():
        """How many app windows/tabs are open (the launcher checks its window appeared)."""
        return {"open": app.state.pages.open}

    @app.post("/api/pages/claim")
    def claim_page(req: PageClaim):
        """"Use it here": this page becomes the active one."""
        app.state.pages.claim(req.page)
        return {"ok": True}

    @app.get("/api/events")
    async def events(request: Request, page: str = ""):
        """Server-Sent Events: the job list, sent whenever it changes, and (event "active")
        which page is the active one."""
        pages = app.state.pages

        async def stream():
            last = -1
            last_active = -1
            idle = 0.0
            pages.opened(page[:64])
            server = getattr(app.state, "uvicorn_server", None)
            try:
                while not await request.is_disconnected():
                    if server is not None and server.should_exit:
                        break  # stopping: end the stream so the shutdown is quick and clean
                    if pages.version != last_active:
                        last_active = pages.version
                        yield f"event: active\ndata: {json.dumps({'page': pages.active})}\n\n"
                    version = app.state.jobs.version
                    if version != last:
                        last = version
                        idle = 0.0
                        yield f"data: {json.dumps(app.state.jobs.snapshot())}\n\n"
                    elif idle >= 15:
                        idle = 0.0
                        yield ": keep-alive\n\n"
                    await asyncio.sleep(0.25)
                    idle += 0.25
            finally:
                pages.closed(time.time())

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    # --- notes (piano roll) ---------------------------------------------------
    @app.get("/api/songs/{slug}/notes")
    def notes_list(slug: str):
        from . import notes as nt

        try:
            summary = library.song_details(slug)
        except KeyError as e:
            raise _not_found(e)
        from . import note_engines as ne

        run = next((r for r in summary["runs"] if r["name"] == summary["run"]), None)
        return {
            "available": nt.available(slug),
            "pitched": nt.pitched_stems(library.every_track(run)) if run else [],
            "engines": nt.found_engines(slug),          # {stem: engines with notes}
            "at_once": [s for s in ("piano", "bass") if run and (c := nt.read_for_chords(slug, s))
                        and c.get("run") == run["name"] and c.get("engine") == ne.default_for(s)],   # done for the chords
            # {stem: engine shown}: the song's choice, else the stem's default, else Basic Pitch
            "chosen": {s: e for s in nt.found_engines(slug) if (e := nt.shown_engine(slug, s))},
            "defaults": {s: ne.default_for(s) for s in (nt.pitched_stems(library.every_track(run)) if run else [])},
            "catalogue": [{"id": e, "name": i["name"], "stems": i["stems"], "about": i["about"],
                           "size_mb": i["size_mb"], "ready": ne.ready(e)} for e, i in ne.ENGINES.items()],
        }

    @app.put("/api/songs/{slug}/notes/{stem}/engine")
    def notes_choose(slug: str, stem: str, req: NoteEngineChoice):
        from . import notes as nt

        try:
            library.song_dir(slug)
            return {"chosen": nt.choose(slug, stem, req.engine)}
        except KeyError as e:
            raise _not_found(e)
        except ValueError as e:
            raise HTTPException(400, str(e))

    # --- score (M8): a stem's notes as sheet music ---
    def _score(slug: str, stem: str, simplify: int, transpose: int, metre: str | None) -> dict:
        from . import score

        try:
            library.song_dir(slug)
            return score.score_for(slug, stem, simplify=max(0, min(2, simplify)), transpose=transpose, metre=metre)
        except KeyError as e:
            raise _not_found(e)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.get("/api/songs/{slug}/score/{stem}.musicxml")
    def score_file(slug: str, stem: str, simplify: int = 1, transpose: int = 0, metre: str | None = None):
        """The score as a MusicXML file (opens in MuseScore, Sibelius, Dorico...)."""
        data = _score(slug, stem, simplify, transpose, metre)
        title = library.song_summary(library.song_dir(slug))["title"]
        suffix = f" ({transpose:+d} st)" if transpose else ""
        name = export.safe_filename(f"{title} - {library.spoken(stem)}{suffix}") + ".musicxml"
        return Response(data["musicxml"], media_type="application/vnd.recordare.musicxml+xml",
                        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{_quote(name)}"})

    @app.get("/api/songs/{slug}/score/{stem}")
    def score_get(slug: str, stem: str, simplify: int = 1, transpose: int = 0, metre: str | None = None):
        """The score for the Score panel: MusicXML plus the beat <-> tick map for its cursor."""
        return _score(slug, stem, simplify, transpose, metre)

    @app.get("/api/songs/{slug}/notes/{stem}.mid")
    def notes_midi(slug: str, stem: str, transpose: int = 0, engine: str | None = None):
        from . import notes as nt

        try:
            data = nt.read(slug, stem, engine)
            title = library.song_summary(library.song_dir(slug))["title"]
            analysis = library.read_analysis(library.song_dir(slug)) or {}
        except KeyError as e:
            raise _not_found(e)
        if not data:
            raise HTTPException(404, f"No notes for {stem} yet.")
        bpm = (analysis.get("tempo") or {}).get("bpm")
        shift = data.get("start", 0.0)  # notes of an excerpt run are in excerpt time
        notes_song = [[n[0] + shift, n[1] + shift, n[2], n[3]] for n in data["notes"]]
        midi = nt.to_midi(notes_song, bpm=bpm, transpose=transpose, name=f"{title} - {library.spoken(stem)}",
                          program=nt.GM_PROGRAMS.get(stem, 0))
        suffix = f" ({transpose:+d} st)" if transpose else ""
        name = export.safe_filename(f"{title} - {library.spoken(stem)}{suffix}") + ".mid"
        return Response(midi, media_type="audio/midi",
                        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{_quote(name)}"})

    @app.get("/api/songs/{slug}/notes/{stem}")
    def notes_get(slug: str, stem: str, engine: str | None = None):
        """A stem's notes: from the engine given, else the one chosen for the song."""
        from . import notes as nt

        try:
            data = nt.read(slug, stem, engine)
        except KeyError as e:
            raise _not_found(e)
        if not data:
            raise HTTPException(404, f"No notes for {stem} yet.")
        return data

    # --- lyrics and cifra ------------------------------------------------------
    @app.get("/api/songs/{slug}/cifra")
    def get_cifra(slug: str):
        from . import cifra as cf
        from . import lyrics as ly

        try:
            library.song_dir(slug)
        except KeyError as e:
            raise _not_found(e)
        lyr = ly.read(slug) or {}
        return {
            "cifra": cf.read(slug),
            "has_words": bool(lyr.get("words")),
            "language": lyr.get("language"),
            "pasted_text": lyr.get("pasted_text", ""),
            "heard_text": ly.heard_text(lyr) if lyr.get("words") else "",
            "model_installed": (ly.model_dir() / "model.bin").is_file(),
        }

    @app.post("/api/songs/{slug}/lyrics")
    def paste_lyrics(slug: str, req: LyricsRequest):
        """Save lyrics typed/pasted by the user (empty = go back to what was heard);
        if the sung words are known, rebuild the cifra now."""
        from . import cifra as cf
        from . import lyrics as ly

        try:
            library.song_dir(slug)
        except KeyError as e:
            raise _not_found(e)
        lyr = ly.read(slug) or {"version": 1, "words": [], "lines": []}
        if req.text.strip():
            lyr["pasted_text"] = req.text.strip()
        else:
            lyr.pop("pasted_text", None)
        ly.write(slug, lyr)
        if lyr.get("words"):
            return {"cifra": cf.build(slug), "needs_transcription": False}
        return {"cifra": None, "needs_transcription": True}

    @app.put("/api/songs/{slug}/cifra")
    def save_cifra(slug: str, req: CifraSave):
        from . import cifra as cf

        current = cf.read(slug)
        if not current:
            raise HTTPException(404, "No cifra for this song yet.")
        current["blocks"] = req.blocks
        current["edited"] = True
        cf.save(slug, current)
        return current

    @app.put("/api/songs/{slug}/cifra/line/{index}")
    def edit_line(slug: str, index: int, req: LineEdit):
        """Replace one lyric line (words and chords), typed ChordPro-style."""
        from . import cifra as cf
        from . import music

        current = _cifra_or_404(slug)
        blocks = current["blocks"]
        if not 0 <= index < len(blocks) or blocks[index]["type"] != "line":
            raise HTTPException(400, "That isn't a lyric line.")
        shift = req.transpose - req.capo
        flats = music.uses_flats(current.get("key"))
        new = cf.from_chordpro(req.chordpro, blocks[index], unname=lambda c: music.transpose_chord(c, -shift, flats))
        if not new["words"]:
            blocks.pop(index)
        else:
            blocks[index] = new
        current["edited"] = True
        cf.save(slug, current)
        return current

    # --- high-quality key change (Rubber Band renders, pitch_hq.py) ----------------------
    @app.post("/api/songs/{slug}/runs/{run}/pitched")
    def pitched(slug: str, run: str, req: PitchRequest):
        """Is the high-quality render of this key ready? If not, queue it (once), and drop
        renders still waiting for keys this song isn't on any more."""
        from . import pitch_hq

        if not -12 <= req.semitones <= 12 or req.semitones == 0:
            raise HTTPException(400, "Key change must be between -12 and +12 semitones (not 0).")
        try:
            st = pitch_hq.status(slug, run, req.semitones, req.formant, req.skip, req.tracks)
        except KeyError as e:
            raise _not_found(e)
        want = {"run": run, "semitones": req.semitones, "formant": req.formant, "skip": sorted(req.skip),
                "tracks": req.tracks}
        jobs = app.state.jobs
        waiting = [j for j in jobs.snapshot_jobs() if j.kind == "pitch" and j.slug == slug and j.state in ("queued", "running")]
        same = next((j for j in waiting if j.payload == want), None)
        for j in waiting:
            if j is not same:   # an older key: stop it (stems it finished stay cached)
                jobs.cancel(j.id)
        if st["ready"]:
            return {**st, "job": None}
        if same is None:
            same = jobs.submit(slug, None, kind="pitch", payload=want)
        return {**st, "job": same.id}

    @app.get("/api/songs/{slug}/runs/{run}/pitched/{tag}/{stem}.flac")
    def pitched_file(slug: str, run: str, tag: str, stem: str):
        try:
            folder = library.song_dir(slug) / "pitched" / library._check_name(run) / library._check_name(tag)
            path = folder / f"{library._check_name(stem)}.flac"
        except (KeyError, ValueError) as e:
            raise _not_found(e)
        if not path.is_file():
            raise HTTPException(404, "Not rendered (yet).")
        return FileResponse(path, media_type="audio/flac")

    @app.put("/api/songs/{slug}/chords")
    def choose_chords(slug: str, req: ChordEngineChoice):
        """Use one chord finder's chords for this song (the cifra follows unless edited)."""
        from . import analysis
        from . import cifra as cf

        try:
            result = analysis.use_chords(slug, req.engine)
        except KeyError as e:
            raise _not_found(e)
        except (RuntimeError, ValueError) as e:
            raise HTTPException(400, str(e))
        return {"analysis": result, "cifra": cf.read(slug)}

    @app.post("/api/songs/{slug}/cifra/rebuild")
    def rebuild_cifra(slug: str):
        from . import cifra as cf

        try:
            return cf.build(slug)
        except KeyError as e:
            raise _not_found(e)
        except RuntimeError as e:
            raise HTTPException(400, str(e))

    def _cifra_or_404(slug: str) -> dict:
        from . import cifra as cf

        try:
            c = cf.read(slug)
        except KeyError as e:
            raise _not_found(e)
        if not c:
            raise HTTPException(404, "No cifra for this song yet.")
        return c

    @app.get("/api/songs/{slug}/cifra.pdf")
    def cifra_pdf(slug: str, transpose: int = 0, capo: int = 0, download: bool = False):
        from . import cifra as cf

        c = _cifra_or_404(slug)
        name = export.safe_filename(f"{c.get('title') or slug} - cifra") + ".pdf"
        disposition = "attachment" if download else "inline"
        return Response(cf.render_pdf(c, transpose, capo), media_type="application/pdf",
                        headers={"Content-Disposition": f"{disposition}; filename*=UTF-8''{_quote(name)}"})

    @app.get("/api/songs/{slug}/cifra.txt")
    def cifra_text(slug: str, transpose: int = 0, capo: int = 0):
        from . import cifra as cf

        return Response(cf.render_text(_cifra_or_404(slug), transpose, capo), media_type="text/plain; charset=utf-8")

    @app.get("/api/songs/{slug}/cifra.html")
    def cifra_html(slug: str, transpose: int = 0, capo: int = 0):
        """The chart with formatting, for Copy (pastes into Word with the chords lined up)."""
        from . import cifra as cf

        return HTMLResponse(cf.render_html(_cifra_or_404(slug), transpose, capo))

    # --- export -------------------------------------------------------------
    @app.post("/api/songs/{slug}/export")
    def do_export(slug: str, req: ExportRequest):
        try:
            from . import settings

            prefs = settings.load()   # the same pitch options as the player
            return export.export(slug, req.run, kind=req.kind, stems=req.stems, mixer=req.mixer,
                                 fmt=req.format, start=req.start, end=req.end,
                                 semitones=req.semitones, speed=req.speed, keep_tone=prefs["keep_tone"],
                                 drums_keep_pitch=prefs["drums_keep_pitch"], hq=prefs["hq_pitch"])
        except KeyError as e:
            raise _not_found(e)
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.get("/api/songs/{slug}/exports/{filename}")
    def download(slug: str, filename: str):
        try:
            path = export.export_path(slug, filename)
        except KeyError as e:
            raise _not_found(e)
        return FileResponse(path, filename=filename)

    @app.post("/api/songs/{slug}/reveal")
    def reveal(slug: str, req: RevealRequest):
        """Show an exported file in Finder / Explorer."""
        try:
            path = export.export_path(slug, req.file)
        except KeyError as e:
            raise _not_found(e)
        if sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(path)])
        elif sys.platform == "win32":
            subprocess.Popen(["explorer", f"/select,{path}"])
        else:
            subprocess.Popen(["xdg-open", str(path.parent)])
        return {"ok": True}

    # --- the web version (web_export.py) ---
    @app.post("/api/songs/{slug}/web/check")
    def web_check(slug: str, req: WebExportRequest):
        """What the package would hold."""
        from . import web_export

        try:
            return web_export.check(slug, req.run, req.mixer)
        except KeyError as e:
            raise _not_found(e)

    @app.post("/api/songs/{slug}/web")
    def web_package(slug: str, req: WebExportRequest):
        if app.state.jobs.active_for(slug):
            raise HTTPException(409, "Something else is still being done with this song. Try again when it's finished.")
        try:
            library.run_info(slug, req.run)
            return {"job": app.state.jobs.submit(slug, None, kind="web", payload=req.model_dump()).id}
        except KeyError as e:
            raise _not_found(e)

    @app.post("/api/web/reveal")
    def web_reveal():
        """Show the website's folder in Finder / Explorer."""
        from . import web_export

        path = web_export.web_dir()
        if not path.is_dir():
            raise HTTPException(404, "Nothing has been exported for the web yet.")
        opener = {"darwin": "open", "win32": "explorer"}.get(sys.platform, "xdg-open")
        subprocess.Popen([opener, str(path)])
        return {"ok": True}

    @app.get("/web-preview")
    def web_preview_start():
        return RedirectResponse("/web-preview/")

    from . import web_export

    app.mount("/web-preview", StaticFiles(directory=web_export.web_dir(), html=True, check_dir=False), name="web-preview")

    # --- the browser app ----------------------------------------------------
    if (WEB_DIR / "index.html").is_file():
        app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
    else:
        @app.get("/", response_class=HTMLResponse)
        def no_ui():
            return ("<h1>CBL Stems</h1><p>The browser app hasn't been built. "
                    "Run <code>npm install && npm run build</code> in the <code>ui</code> folder.</p>")

    return app


def _quote(name: str) -> str:
    from urllib.parse import quote

    return quote(name)


def free_port(preferred: int) -> int:
    for port in [preferred, *range(preferred + 1, preferred + 20)]:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            # Like the server itself: a port just freed by Ctrl+C counts as free, so a
            # restart keeps the same address (and the open browser tab keeps working).
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise RuntimeError(f"No free port near {preferred}. Use --port to pick one.")


def run(port: int = DEFAULT_PORT, open_browser: bool = True) -> int:
    """Serve the app until Ctrl+C or the Quit button. Returns the exit code
    (RESTART_EXIT_CODE asks the packaged app's launcher to start it again)."""
    import uvicorn

    port = free_port(port)
    url = f"http://127.0.0.1:{port}"
    print(f"CBL Stems {__version__} is running at {url}", flush=True)
    if not paths.packaged():
        print("Keep this window open while you use the app. Press Ctrl+C to stop.")
    if open_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    app = create_app()
    app.state.exit_code = 0
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning",
                                           timeout_graceful_shutdown=2))
    app.state.uvicorn_server = server
    if paths.packaged():
        def watch() -> None:  # closing the last window quits (see PageWatch)
            while not server.should_exit:
                time.sleep(1)
                busy = any(j["state"] in ("queued", "running") for j in app.state.jobs.snapshot())
                if app.state.pages.should_quit(time.time(), busy):
                    print("The last window was closed: stopping.", flush=True)
                    server.should_exit = True

        threading.Thread(target=watch, name="cbl-stems-pagewatch", daemon=True).start()
    server.run()
    return app.state.exit_code
