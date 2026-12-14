"""Separation and analysis jobs, run one at a time in a background thread.

The web server adds jobs here and reads their state; the worker thread does the
slow work so the app never freezes. Jobs live in memory only: if the app is
closed, a running job stops and the queue is forgotten (the stems already
written stay on disk).
"""

from __future__ import annotations

import itertools
import threading
import time
import traceback
from dataclasses import asdict, dataclass, field
from typing import Callable

from . import library

# The function that does the work. Tests swap in a fake one.
#   run_fn(job, progress, should_cancel, log) -> run name
RunFn = Callable[["Job", Callable[[float], None], Callable[[], bool], Callable[[str], None]], str]

KEEP_FINISHED = 30


@dataclass
class Job:
    id: int
    slug: str
    title: str
    model_id: str | None
    kind: str = "separate"               # "separate", "analyse", "lyrics" or "notes"
    language: str | None = None          # lyrics: "pt", "en"... (None = detect)
    device: str = "auto"
    stems: list[str] | None = None       # stems to keep (None = all)
    state: str = "queued"                # queued, running, done, failed, cancelled
    progress: float = 0.0                # 0..1 of the separation itself
    message: str = "Waiting"
    device_name: str = ""
    error: str = ""
    run: str = ""                        # stems/<run> folder, when done
    created_at: float = field(default_factory=time.time)
    started_at: float | None = None
    progress_started_at: float | None = None
    finished_at: float | None = None
    cancel_requested: bool = False

    def eta_seconds(self) -> float | None:
        if self.state != "running" or not self.progress_started_at or self.progress <= 0.02:
            return None
        elapsed = time.time() - self.progress_started_at
        return max(0.0, elapsed / self.progress - elapsed)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["eta_seconds"] = self.eta_seconds()
        d["elapsed_seconds"] = (self.finished_at or time.time()) - self.started_at if self.started_at else None
        return d


def real_work(job: Job, progress, should_cancel, log) -> str:
    """Do the job: separate the song, or analyse it (both import PyTorch)."""
    if job.kind == "analyse":
        from . import analysis

        analysis.analyse(job.slug, job.device, progress=progress, should_cancel=should_cancel, log=log)
        return ""
    if job.kind == "notes":
        from . import notes

        notes.transcribe(job.slug, job.stems, progress=progress, should_cancel=should_cancel, log=log)
        return ""
    if job.kind == "lyrics":
        from . import cifra, lyrics

        lyrics.transcribe_in_subprocess(job.slug, job.language, progress=progress, should_cancel=should_cancel, log=log)
        old = cifra.read(job.slug)
        if not (old and old.get("edited")):   # never overwrite chords you've corrected
            cifra.build(job.slug)
        return ""
    return real_separation(job, progress, should_cancel, log)


def real_separation(job: Job, progress, should_cancel, log) -> str:
    """Separate the song's source file with the chosen model."""
    from . import devices, registry, separate

    folder = library.song_dir(job.slug)
    src = library.source_file(folder)
    if not src:
        raise RuntimeError("This song has no source file.")
    model = registry.load().get(job.model_id)
    job.model_id = model.id
    dev = devices.pick(job.device)
    job.device_name = devices.describe(dev)
    log(f"Loading {model.name}")
    separate.separate_file(
        src, model, device_pref=dev.type, song_folder=folder, keep_stems=job.stems,
        progress=progress, should_cancel=should_cancel, log=log,
    )
    return model.id


class JobManager:
    def __init__(self, run_fn: RunFn = real_work, analyse_after_separation: bool = True):
        self._run_fn = run_fn
        self.analyse_after_separation = analyse_after_separation
        self._jobs: list[Job] = []
        self._ids = itertools.count(1)
        self._lock = threading.Lock()
        self._wake = threading.Condition(self._lock)
        self.version = 0                  # goes up on every change (the UI listens for this)
        self._worker = threading.Thread(target=self._loop, name="cbl-stems-jobs", daemon=True)
        self._worker.start()

    # --- used by the web server ---------------------------------------------
    def submit(self, slug: str, model_id: str | None, device: str = "auto", stems: list[str] | None = None,
               kind: str = "separate", language: str | None = None) -> Job:
        if kind not in ("separate", "analyse", "lyrics", "notes"):
            raise ValueError(f"Unknown job kind '{kind}'")
        folder = library.song_dir(slug)  # raises if the song doesn't exist
        title = library.song_summary(folder)["title"]
        with self._lock:
            job = Job(id=next(self._ids), slug=slug, title=title, model_id=model_id, device=device,
                      stems=list(stems) if stems else None, kind=kind, language=language)
            self._jobs.append(job)
            self._changed()
            self._wake.notify_all()
            return job

    def cancel(self, job_id: int) -> bool:
        with self._lock:
            for job in self._jobs:
                if job.id == job_id and job.state in ("queued", "running"):
                    job.cancel_requested = True
                    if job.state == "queued":
                        job.state, job.message, job.finished_at = "cancelled", "Cancelled", time.time()
                    else:
                        job.message = "Cancelling..."
                    self._changed()
                    return True
        return False

    def snapshot(self) -> list[dict]:
        with self._lock:
            return [j.to_dict() for j in self._jobs]

    def active_for(self, slug: str) -> Job | None:
        with self._lock:
            for j in self._jobs:
                if j.slug == slug and j.state in ("queued", "running"):
                    return j
        return None

    def wait_idle(self, timeout: float = 30) -> bool:
        """For tests: wait until nothing is queued or running."""
        end = time.time() + timeout
        while time.time() < end:
            with self._lock:
                if all(j.state not in ("queued", "running") for j in self._jobs):
                    return True
            time.sleep(0.02)
        return False

    # --- the worker ---------------------------------------------------------
    def _changed(self) -> None:
        self.version += 1  # called with the lock held

    def _next(self) -> Job:
        with self._lock:
            while True:
                for job in self._jobs:
                    if job.state == "queued":
                        job.state, job.started_at, job.message = "running", time.time(), "Starting"
                        self._changed()
                        return job
                self._wake.wait()

    def _loop(self) -> None:
        while True:
            job = self._next()
            last_shown = [-1.0]

            def progress(frac: float, job=job) -> None:
                with self._lock:
                    job.progress = float(frac)
                    if frac - last_shown[0] >= 0.002 or frac >= 1:  # don't flood the UI
                        last_shown[0] = frac
                        self._changed()

            def should_cancel(job=job) -> bool:
                return job.cancel_requested

            def log(text: str, job=job) -> None:
                # separate_file() reports its steps as text lines; turn them into a short status.
                with self._lock:
                    if text.startswith("Device: "):
                        job.device_name = job.device_name or text.removeprefix("Device: ")
                    elif text.startswith(("Chunk ", "Finding the beats", "Listening")):  # just before the slow part
                        job.message = "Separating" if text.startswith("Chunk") else text.split(" (")[0]
                        if job.progress_started_at is None:  # the time-left estimate counts from here
                            job.progress_started_at = time.time()
                    elif text.startswith(("Loading", "Out of memory", "Downloading", "Finding", "Working", "Listening")):
                        job.message = text
                    self._changed()

            try:
                run = self._run_fn(job, progress, should_cancel, log)
                if job.kind == "separate":
                    # The newest separation becomes the one the song view plays...
                    library.update_project(job.slug, {"run": run})
                    # ...and the song is analysed straight after (beats, BPM, key, chords).
                    # Queued before this job shows as done, so nobody sees an idle gap.
                    if self.analyse_after_separation:
                        self.submit(job.slug, None, job.device, kind="analyse")
                with self._lock:
                    job.state, job.message, job.run, job.progress = "done", "Done", run, 1.0
            except Exception as e:  # noqa: BLE001
                cancelled = type(e).__name__ == "Cancelled" or job.cancel_requested
                with self._lock:
                    if cancelled:
                        job.state, job.message = "cancelled", "Cancelled"
                    else:
                        job.state, job.message, job.error = "failed", "Failed", str(e) or type(e).__name__
                        traceback.print_exc()
            finally:
                with self._lock:
                    job.finished_at = time.time()
                    done = [j for j in self._jobs if j.state not in ("queued", "running")]
                    for old in done[:-KEEP_FINISHED]:
                        self._jobs.remove(old)
                    self._changed()
                _free_gpu_memory()


def _free_gpu_memory() -> None:
    import gc
    import sys

    gc.collect()
    torch = sys.modules.get("torch")
    if torch is None:
        return
    try:
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        elif getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
            torch.mps.empty_cache()
    except Exception:
        pass
