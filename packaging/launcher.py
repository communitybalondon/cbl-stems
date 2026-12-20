"""CBL Stems launcher: what the Mac app and the Windows shortcut run.

Standard library only: it runs (through the bundled `uv`) before anything else is
installed. It
  1. opens the browser on the app if CBL Stems is already running;
  2. the first time, or after an update: copies the app's code to its own folder,
     has uv install Python and the packages there, and shows the progress in the
     browser (5-15 minutes the first time, depending on the internet);
  3. starts the engine (`python -m cbl_stems.cli app`) and opens the browser;
  4. starts the engine again when it asks for a restart (exit code 3, e.g. after
     choosing another songs folder); if it stops unexpectedly, shows what happened.

Folders:
  support  Mac: ~/Library/Application Support/CBL Stems
           Windows: %LOCALAPPDATA%\\CBL Stems    (others: ~/.local/share/cbl-stems)
           app/ (code copy), env/ (Python + packages), models/, settings.json, logs/
  songs    settings.json "library", default Documents/CBL Stems
"""

from __future__ import annotations

import hashlib
import html
import json
import logging
import logging.handlers
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PYTHON = "3.13"
FIRST_PORT = 8765
RESTART_EXIT_CODE = 3
# What downloaded updates may rely on in this launcher. An update that needs more
# (its min_launcher is higher) is offered as a new installer instead.
LAUNCHER_API = 1
HERE = Path(__file__).resolve().parent          # the bundled code (pyproject.toml, uv.lock, src/, ...)
BUILD = json.loads((HERE / "build.json").read_text(encoding="utf-8")) if (HERE / "build.json").is_file() \
    else {"version": "dev", "build_id": "dev"}
CURRENT: dict = {}  # the build being run (this app's own, or an update installed from the app)
WINDOWS = sys.platform == "win32"
MAC = sys.platform == "darwin"


# --- folders ---------------------------------------------------------------------------------
def support_dir() -> Path:
    if os.environ.get("CBL_STEMS_SUPPORT"):
        return Path(os.environ["CBL_STEMS_SUPPORT"])
    if MAC:
        return Path.home() / "Library" / "Application Support" / "CBL Stems"
    if WINDOWS:
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "CBL Stems"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "cbl-stems"


def documents_dir() -> Path:
    if WINDOWS:  # Documents may be moved (e.g. into OneDrive): ask Windows where it is
        try:
            import winreg

            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                 r"Software\\Microsoft\\Windows\\CurrentVersion\\Explorer\\User Shell Folders")
            value, _ = winreg.QueryValueEx(key, "Personal")
            return Path(os.path.expandvars(value))
        except OSError:
            pass
    return Path.home() / "Documents"


SUPPORT = support_dir()
CODE = SUPPORT / "app"
ENV = SUPPORT / "env"
MODELS = SUPPORT / "models"
SETTINGS = SUPPORT / "settings.json"
LOGS = SUPPORT / "logs"
STAMP = ENV / ".cbl-stems-build"
RUNNING = SUPPORT / "running.json"
UPDATES = SUPPORT / "updates"          # downloaded updates, checked and unpacked by the app
FAILED = UPDATES / "failed.json"       # an update that didn't install (the app shows it)


def songs_dir() -> Path:
    try:
        chosen = json.loads(SETTINGS.read_text(encoding="utf-8")).get("library") or ""
    except (OSError, ValueError):
        chosen = ""
    return Path(chosen) if chosen else documents_dir() / "CBL Stems"


def uv_exe() -> str:
    for p in (HERE.parent / ("uv.exe" if WINDOWS else "uv"), HERE / ("uv.exe" if WINDOWS else "uv")):
        if p.is_file():
            return str(p)
    found = shutil.which("uv")
    if not found:
        raise RuntimeError("uv wasn't found next to the app. Reinstall CBL Stems.")
    return found


def env_python() -> Path:
    return ENV / ("Scripts/python.exe" if WINDOWS else "bin/python")


def no_window() -> dict:
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS else {}


log = logging.getLogger("cbl-stems-launcher")


# --- Windows: which PyTorch ----------------------------------------------------------------------
def has_nvidia() -> bool:
    if not WINDOWS:
        return False
    if shutil.which("nvidia-smi"):
        return True
    return (Path(os.environ.get("SystemRoot", r"C:\\Windows")) / "System32" / "nvidia-smi.exe").is_file()


def locked_torch_version() -> str:
    """The PyTorch version uv.lock picked for Windows (e.g. 2.14.1+cu126 -> 2.14.1)."""
    text = (CODE / "uv.lock").read_text(encoding="utf-8")
    versions = re.findall(r'\[\[package\]\]\nname = "torch"\nversion = "([^"]+)"', text)
    for v in versions:
        if "+cu" in v:
            return v.split("+")[0]
    if versions:
        return versions[0].split("+")[0]
    raise RuntimeError("uv.lock has no torch entry.")


def torch_flavour() -> str:
    if not WINDOWS:
        return "default"
    return "cuda" if has_nvidia() else "cpu"


# --- which code to run --------------------------------------------------------------------------
def version_key(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", v or ""))


def read_build(folder: Path) -> dict | None:
    try:
        b = json.loads((folder / "build.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return b if isinstance(b, dict) and b.get("version") and b.get("build_id") else None


def failed_version() -> str:
    try:
        return str(json.loads(FAILED.read_text(encoding="utf-8")).get("version", ""))
    except (OSError, ValueError, AttributeError):
        return ""


def downloaded_updates() -> list[tuple[Path, dict]]:
    """Updates the app downloaded and checked (ready.json is written last), that this launcher
    can run and that haven't failed to install."""
    found = []
    if not UPDATES.is_dir():
        return found
    failed = failed_version()
    for d in sorted(UPDATES.iterdir()):
        if not d.is_dir() or d.name.endswith(".tmp"):
            continue
        try:
            ready = json.loads((d / "ready.json").read_text(encoding="utf-8"))
            needs = int(ready.get("min_launcher", 1))
        except (OSError, ValueError, TypeError, AttributeError):
            continue
        b = read_build(d)
        if b and b["version"] != failed and needs <= LAUNCHER_API:
            found.append((d, b))
    return found


def wanted_stamp(build: dict | None = None) -> str:
    return f"{(build or BUILD)['build_id']}|{torch_flavour()}"


def installed_ok(build: dict | None) -> bool:
    """The app folder holds a complete install of this build (the stamp is written last)."""
    try:
        return bool(build) and env_python().is_file() and \
            STAMP.read_text(encoding="utf-8").strip() == wanted_stamp(build)
    except OSError:
        return False


def pick_code() -> tuple[Path, dict]:
    """The code to run: the newest of this app's own copy and the downloaded updates, or what's
    installed already when that's as new (an update installed earlier, or this same build)."""
    best = (HERE, BUILD)
    for cand in downloaded_updates():
        if version_key(cand[1]["version"]) > version_key(best[1]["version"]):
            best = cand
    installed = read_build(CODE)
    if installed_ok(installed) and (installed["build_id"] == best[1]["build_id"]
                                    or version_key(installed["version"]) > version_key(best[1]["version"])):
        return CODE, installed
    return best


def needs_setup() -> bool:
    return pick_code()[0] != CODE


def tidy_updates(current: dict) -> None:
    """Drop downloaded updates older than what's now installed (keep this one: it's what we'd
    go back to if a later update fails), and a failure record for an older version."""
    if not UPDATES.is_dir():
        return
    now = version_key(current["version"])
    for d in UPDATES.iterdir():
        leftover = d.name.endswith((".tmp", ".zip.part"))  # an interrupted download
        older = d.is_dir() and not leftover and version_key(d.name) < now
        if leftover or older:
            if d.is_dir():
                shutil.rmtree(d, ignore_errors=True)
            else:
                d.unlink(missing_ok=True)
    if failed_version() and version_key(failed_version()) <= now:
        FAILED.unlink(missing_ok=True)


# --- the setup page --------------------------------------------------------------------------
class Status:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.steps = [
            ["copy", "Copying the app", "todo"],
            ["python", "Installing Python and the packages (the big part: about 1 GB on a Mac, "
                       "2.5 GB on Windows with an NVIDIA card, 300 MB without)", "todo"],
            ["start", "Starting CBL Stems", "todo"],
        ]
        self.lines: list[str] = []
        self.mode = "starting"  # "setup" (first start / after an update) or "starting" (every other start)
        self.state = "setup"    # setup, starting, engine (the app is up: go there), crashed
        self.engine_url = ""
        self.sent_engine = 0.0  # when the start screen was told the app is up (it moves itself there)
        self.error = ""
        self.started = time.time()
        self.retry = threading.Event()
        self.version = BUILD["version"]  # the version being set up / started
        self.last_poll = 0.0  # when the setup page last asked for news (so we know it's showing)

    def step(self, key: str, state: str) -> None:
        with self.lock:
            for s in self.steps:
                if s[0] == key:
                    s[2] = state

    def line(self, text: str) -> None:
        text = text.rstrip()
        if not text:
            return
        log.info("  %s", text)
        with self.lock:
            self.lines = (self.lines + [text])[-8:]

    def to_json(self) -> bytes:
        with self.lock:
            if self.state == "engine" and not self.sent_engine:
                self.sent_engine = time.time()
            return json.dumps({"state": self.state, "mode": self.mode, "steps": self.steps, "lines": self.lines,
                               "error": self.error, "engine_url": self.engine_url,
                               "elapsed": round(time.time() - self.started), "version": self.version}).encode()


PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>CBL Stems</title>
<style>
body{background:#111318;color:#e6e8ee;font:15px/1.5 -apple-system,Segoe UI,sans-serif;margin:0;display:flex;justify-content:center}
main{max-width:640px;margin:64px 24px}h1{font-size:22px;margin:0 0 4px}.muted{color:#8a8f9a}
ol{list-style:none;padding:0;margin:24px 0}li{padding:6px 0 6px 30px;position:relative}
li:before{content:"";position:absolute;left:4px;top:12px;width:12px;height:12px;border-radius:50%;border:2px solid #444a57}
li.doing:before{border-color:#f5b83d;border-right-color:transparent;animation:spin 1s linear infinite}
li.done:before{background:#3ecf8e;border-color:#3ecf8e}li.failed:before{background:#ef5b5b;border-color:#ef5b5b}
@keyframes spin{to{transform:rotate(360deg)}}
pre{background:#1a1d24;border:1px solid #2a2e38;border-radius:8px;padding:10px 12px;font-size:12px;color:#aab;white-space:pre-wrap;min-height:60px}
.err{color:#ef5b5b}button{font:inherit;background:#f5b83d;color:#111;border:0;border-radius:8px;padding:8px 16px;cursor:pointer}
</style></head><body><main>
<h1>CBL Stems</h1><div class="muted" id="sub">Starting…</div>
<ol id="steps"></ol><pre id="lines"></pre><div id="err"></div>
<p class="muted" id="foot">Keep this tab open: the app opens here when it's ready. It's fine to leave the computer meanwhile.</p>
<script>
const $=id=>document.getElementById(id);
async function app(){try{const r=await fetch('/api/info');if(r.ok){location.replace('/');return true}}catch(e){}return false}
async function tick(){
  let s=null;try{const r=await fetch('/setup/status');if(r.ok)s=await r.json()}catch(e){}
  if(!s){await app();return}
  if(s.state==='engine'){if(s.engine_url)location.replace(s.engine_url);else await app();return}
  const m=Math.floor(s.elapsed/60),sec=s.elapsed%60;
  const starting=s.mode==='starting'&&s.state!=='crashed';
  $('steps').innerHTML=starting?'<li class="doing">Starting CBL Stems</li>':s.steps.map(x=>`<li class="${x[2]}">${x[1]}</li>`).join('');
  $('lines').textContent=s.lines.join('\\n');$('lines').style.display=starting?'none':'';
  if(s.state==='crashed'){$('sub').textContent='CBL Stems stopped unexpectedly.';$('steps').innerHTML='';$('foot').textContent=''}
  else if(starting){$('sub').textContent=`CBL Stems ${s.version} is starting${s.elapsed>8?` (${s.elapsed} s)`:''}.`;
    $('foot').textContent=s.elapsed>8?'The first start after installing or updating takes longer: your computer checks the new files once.':''}
  else $('sub').textContent=`Setting up CBL Stems ${s.version}: ${m} min ${sec} s so far. This only happens the first time (and after an update).`;
  $('err').innerHTML=s.error?`<p class="err">${s.error}</p><button onclick="fetch('/setup/retry',{method:'POST'})">Try again</button>`:'';
}
setInterval(tick,800);tick();
</script></main></body></html>"""


class SetupServer:
    """Serves the setup / problem page on the app's port until the engine takes over."""

    def __init__(self, port: int, status: Status) -> None:
        status_ref = status

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):  # quiet
                pass

            def _send(self, code: int, body: bytes, ctype: str) -> None:
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path.startswith("/setup/status"):
                    status_ref.last_poll = time.time()
                    self._send(200, status_ref.to_json(), "application/json")
                elif self.path.startswith("/api/"):
                    self._send(503, b"{}", "application/json")  # the engine isn't up yet
                else:
                    self._send(200, PAGE.encode(), "text/html; charset=utf-8")

            def do_POST(self):
                if self.path.startswith("/setup/retry"):
                    status_ref.retry.set()
                    self._send(200, b"{}", "application/json")
                else:
                    self._send(404, b"{}", "application/json")

        ThreadingHTTPServer.allow_reuse_address = True
        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


# --- setup -----------------------------------------------------------------------------------
def run_logged(cmd: list[str], status: Status, env: dict | None = None) -> None:
    log.info("$ %s", " ".join(cmd))
    proc = subprocess.Popen(cmd, cwd=CODE, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", errors="replace", **no_window())
    assert proc.stdout
    for line in proc.stdout:
        status.line(line)
    if proc.wait() != 0:
        raise RuntimeError(f"{Path(cmd[0]).name} {cmd[1]} failed (exit code {proc.returncode}). "
                           "Check the internet connection and press Try again.")


def setup(status: Status, source: Path | None = None, build: dict | None = None) -> None:
    """Copy the code (this app's own, or a downloaded update) and install Python + packages
    into SUPPORT."""
    source, build = source or HERE, build or BUILD
    status.step("copy", "doing")
    if STAMP.exists():
        STAMP.unlink()  # first: a half-copied app is never taken for a complete one
    if CODE.exists():
        shutil.rmtree(CODE)
    shutil.copytree(source, CODE, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "uv", "uv.exe", "ready.json"))
    status.step("copy", "done")

    status.step("python", "doing")
    uv = uv_exe()
    env = {**os.environ, "UV_PROJECT_ENVIRONMENT": str(ENV), "UV_PYTHON_PREFERENCE": "only-managed",
           "UV_NO_PROGRESS": "1", "NO_COLOR": "1"}
    flavour = torch_flavour()
    cmd = [uv, "sync", "--frozen", "--no-dev", "--python", PYTHON]
    if flavour == "cpu":
        cmd += ["--no-install-package", "torch"]  # the 2.5 GB NVIDIA build: no use without an NVIDIA card
    run_logged(cmd, status, env)
    if flavour == "cpu":
        version = locked_torch_version()
        status.line(f"No NVIDIA card: installing the CPU build of PyTorch {version}")
        # PyPI's Windows builds of PyTorch are the CPU ones.
        run_logged([uv, "pip", "install", "--python", str(env_python()), f"torch=={version}",
                    "--index-url", "https://pypi.org/simple"], status, env)
    STAMP.write_text(wanted_stamp(build), encoding="utf-8")
    status.step("python", "done")


def install(status: Status) -> None:
    """Set up whatever pick_code() chooses. If a downloaded update fails to install, note it
    (the app says so), and go back to the version before it."""
    while True:
        source, build = pick_code()
        if source == CODE:
            CURRENT.update(build)
            return
        with status.lock:
            status.version = build["version"]
        try:
            setup(status, source, build)
        except Exception as e:
            if source.parent != UPDATES:
                raise
            log.error("update %s didn't install: %s\n%s", build["version"], e, traceback.format_exc())
            UPDATES.mkdir(parents=True, exist_ok=True)
            FAILED.write_text(json.dumps({"version": build["version"], "error": str(e)}), encoding="utf-8")
            status.line(f"The update to {build['version']} didn't install. Going back to the version you had.")
            with status.lock:
                status.steps = [[k, t, "todo"] for k, t, _ in status.steps]
            continue
        CURRENT.update(build)
        tidy_updates(build)
        return


def install_until_done(status: Status) -> None:
    """install(), showing any problem on the page; its Try again runs it again."""
    while True:
        try:
            install(status)
            return
        except Exception as e:
            log.error("setup failed: %s\n%s", e, traceback.format_exc())
            with status.lock:
                status.error = html.escape(str(e))
                for s in status.steps:
                    if s[2] == "doing":
                        s[2] = "failed"
            status.retry.clear()
            status.retry.wait()
            with status.lock:
                status.error = ""
                status.steps = [[k, t, "todo"] for k, t, _ in status.steps]
                status.started = time.time()


# --- the engine ------------------------------------------------------------------------------
def port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def pick_port() -> int:
    for port in range(FIRST_PORT, FIRST_PORT + 30):
        if port_free(port):
            return port
    raise RuntimeError("No free port for CBL Stems.")


def engine_answers(port: int, timeout: float = 1.0) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/songs", timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def running_port() -> int | None:
    try:
        return int(json.loads(RUNNING.read_text(encoding="utf-8"))["port"])
    except (OSError, ValueError, KeyError):
        return None


def take_lock():
    """Only one launcher at a time: hold a lock on a file for as long as we run.
    Returns the open file (keep it), or None if another launcher has it."""
    f = open(SUPPORT / "launcher.lock", "a+")
    try:
        if WINDOWS:
            import msvcrt

            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def engine_env() -> dict:
    songs = songs_dir()
    songs.mkdir(parents=True, exist_ok=True)
    return {
        **os.environ,
        "CBL_STEMS_HOME": str(songs),
        "CBL_STEMS_MODELS": str(MODELS),
        "CBL_STEMS_SETTINGS": str(SETTINGS),
        "CBL_STEMS_LOGS": str(LOGS),
        "CBL_STEMS_PACKAGED": "1",
        "CBL_STEMS_UPDATES": str(UPDATES),
        "CBL_STEMS_LAUNCHER_API": str(LAUNCHER_API),
        "PYTHONUNBUFFERED": "1",
        "PYTORCH_ENABLE_MPS_FALLBACK": "1",
    }


def run_engine(port: int) -> int:
    """Run the engine until it stops; returns its exit code."""
    out = open(LOGS / "engine.log", "a", encoding="utf-8")
    out.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} CBL Stems {CURRENT.get('version', BUILD['version'])} on port {port}\n")
    out.flush()
    proc = subprocess.Popen([str(env_python()), "-m", "cbl_stems.cli", "app", "--port", str(port), "--no-browser"],
                            cwd=CODE, env=engine_env(), stdout=out, stderr=subprocess.STDOUT, **no_window())
    code = proc.wait()
    out.close()
    return code


def wait_until_up(port: int, seconds: float = 180) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        if engine_answers(port):
            return True
        time.sleep(0.3)
    return False


def log_tail(n: int = 25) -> str:
    try:
        return "\n".join((LOGS / "engine.log").read_text(encoding="utf-8", errors="replace").splitlines()[-n:])
    except OSError:
        return ""


def app_window_browser() -> str | None:
    """A Chromium browser that can open a page as an app window (no tabs, no address bar):
    Chrome first (what CBL Stems is tested in), then Edge (on every Windows PC), Brave, Chromium."""
    home = Path.home()
    if MAC:
        names = ["Google Chrome", "Microsoft Edge", "Brave Browser", "Chromium"]
        for base in (Path("/Applications"), home / "Applications"):
            for n in names:
                exe = base / f"{n}.app" / "Contents" / "MacOS" / n
                if exe.is_file():
                    return str(exe)
        return None
    if WINDOWS:
        roots = [os.environ.get(v) for v in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")]
        rels = [r"Google\Chrome\Application\chrome.exe", r"Microsoft\Edge\Application\msedge.exe",
                r"BraveSoftware\Brave-Browser\Application\brave.exe"]
        for rel in rels:
            for root in roots:
                if root and (Path(root) / rel).is_file():
                    return str(Path(root) / rel)
        return None
    for n in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge"):
        if shutil.which(n):
            return shutil.which(n)
    return None


def wants_app_window() -> bool:
    try:
        return json.loads(SETTINGS.read_text(encoding="utf-8")).get("app_window", True) is not False
    except (OSError, ValueError):
        return True


WINDOW_PROFILE = SUPPORT / "window"   # the app window's own browser profile
APP_WINDOW = {"used": False}           # did we open one (so Quit can close it)


def window_command(exe: str, url: str) -> list[str]:
    flags = [f"--app={url}", f"--user-data-dir={WINDOW_PROFILE}", "--no-first-run",
             "--no-default-browser-check", "--window-size=1440,920", "--class=CBLStems"]
    if MAC and ".app/Contents/MacOS/" in exe:
        # Through macOS's `open`, like the Finder does: the browser runs as its own app, with a Dock
        # icon and normal priority. Started directly from here it would count as a hidden helper of
        # CBL Stems (which has no Dock icon) and macOS would slow it down.
        bundle = exe.split(".app/Contents/MacOS/")[0] + ".app"
        return ["open", "-n", "-a", bundle, "--args", *flags]
    return [exe, *flags]


def close_app_window() -> None:
    """Close the app window (when CBL Stems stops): every browser process using its own profile.
    A page can't always close its own window, so Quit relies on this."""
    if not APP_WINDOW["used"]:
        return
    try:
        if WINDOWS:
            script = ("Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*"
                      + str(WINDOW_PROFILE).replace("'", "''") + "*' } | "
                      "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }")
            subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                           timeout=20, capture_output=True, **no_window())
        else:
            # (no leading "--" in the pattern: pkill would read it as one of its own options)
            r = subprocess.run(["pkill", "-TERM", "-f", f"user-data-dir={WINDOW_PROFILE}"], timeout=10,
                               capture_output=True, text=True)
            if r.returncode > 1:  # 1 = nothing to close
                raise OSError(r.stderr.strip())
        log.info("closed the app window")
    except (OSError, subprocess.SubprocessError) as e:
        log.info("couldn't close the app window: %s", e)


SHOWING: dict = {"status": None}  # the setup page's Status while it's up (to see that it's being shown)


def _page_showing(port: int) -> bool:
    status = SHOWING["status"]
    if status is not None and time.time() - status.last_poll < 3:
        return True
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/pages", timeout=1) as r:
            return json.loads(r.read()).get("open", 0) > 0
    except Exception:
        return False


def _tab_if_no_window(port: int, url: str, wait: float = 40.0) -> None:
    """If the app window didn't appear (browser failed to start), use a normal tab instead."""
    end = time.time() + wait
    while time.time() < end:
        if _page_showing(port):
            return
        time.sleep(0.5)
    log.info("the app window didn't appear: opening a browser tab instead")
    webbrowser.open(url)


def open_browser(url: str, engine_port: int, check: bool = True) -> None:
    """Show CBL Stems: in its own app window if Chrome/Edge is installed (and wanted), else a tab.
    The window uses its own browser profile (SUPPORT/window): your normal tabs and windows aren't
    touched, and it remembers its size and place. With check, a normal tab is opened if no page
    has shown up 40 s later (the browser failed to start)."""
    exe = app_window_browser() if wants_app_window() else None
    if exe:
        try:
            flags = {"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP} if WINDOWS \
                else {"start_new_session": True}
            subprocess.Popen(window_command(exe, url), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, **flags)
            APP_WINDOW["used"] = True
            log.info("opened an app window with %s (%s)", exe, url)
            if check:
                threading.Thread(target=_tab_if_no_window, args=(engine_port, url), daemon=True).start()
            return
        except OSError as e:
            log.info("couldn't open an app window (%s): using the default browser", e)
    webbrowser.open(url)


def _stop_splash_when_done(splash: "SetupServer", status: Status) -> None:
    """Keep the start screen up until it has been told where the app is (or a minute)."""
    end = time.time() + 60
    while time.time() < end and not status.sent_engine:
        time.sleep(0.5)
    time.sleep(3)
    splash.stop()


def main() -> int:
    SUPPORT.mkdir(parents=True, exist_ok=True)
    LOGS.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(LOGS / "launcher.log", maxBytes=1_000_000, backupCount=2,
                                                   encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    log.info("CBL Stems %s launcher (%s), code in %s", BUILD["version"], sys.platform, HERE)

    lock = take_lock()
    if lock is None:
        # Another launcher is running (starting, or the app is open): just show it.
        for _ in range(50):  # it writes its port as soon as it has one
            port = running_port()
            if port:
                log.info("already running on port %s: showing it", port)
                open_browser(f"http://127.0.0.1:{port}/", port, check=False)
                return 0
            time.sleep(0.2)
        log.info("another launcher is running but gave no port")
        return 0

    # The start screen gets an address of its own, so it stays up (showing progress) the whole
    # time the engine takes to start; then it moves itself to the app's address.
    port = pick_port()                     # the app's address (8765 when free)
    status = Status()
    status.mode = "setup" if needs_setup() else "starting"
    SHOWING["status"] = status
    splash: SetupServer | None = SetupServer(0, status)
    RUNNING.write_text(json.dumps({"port": splash.port, "pid": os.getpid()}), encoding="utf-8")
    open_browser(f"http://127.0.0.1:{splash.port}/", port)

    install_until_done(status)  # first start, or an update: copy the code and install packages
    log.info("running CBL Stems %s", CURRENT.get("version"))

    crash_page: SetupServer | None = None
    while True:
        status.step("start", "doing")
        with status.lock:
            if status.state != "engine":
                status.state = "starting"
        if crash_page:
            crash_page.stop()
            crash_page = None
        result: dict = {}
        t = threading.Thread(target=lambda: result.setdefault("code", run_engine(port)), daemon=True)
        t0 = time.time()
        t.start()
        if wait_until_up(port):
            log.info("engine answering after %.1f s", time.time() - t0)
            RUNNING.write_text(json.dumps({"port": port, "pid": os.getpid()}), encoding="utf-8")
            with status.lock:
                status.state = "engine"
                status.engine_url = f"http://127.0.0.1:{port}/"
            status.step("start", "done")
            if splash:
                threading.Thread(target=_stop_splash_when_done, args=(splash, status), daemon=True).start()
                splash = None
        t.join()
        code = result.get("code", 1)
        log.info("engine stopped (exit code %s)", code)
        if code == RESTART_EXIT_CODE:
            # e.g. a new songs folder, or an update to install: same address, the app's page
            # reloads by itself (showing the setup page meanwhile, for an update).
            if needs_setup():
                with status.lock:
                    status.mode, status.state, status.error = "setup", "setup", ""
                    status.steps = [[k, t, "todo"] for k, t, _ in status.steps]
                    status.lines, status.started, status.sent_engine = [], time.time(), 0.0
                page = SetupServer(port, status)
                try:
                    install_until_done(status)
                finally:
                    page.stop()
            continue
        if code == 0:
            RUNNING.unlink(missing_ok=True)
            close_app_window()  # Quit pressed (or the window was closed already: nothing to do)
            return 0
        # Crashed: say so where the window is (the app's address, or the start screen if it never
        # came up), with the end of the log; "Try again" starts it again.
        with status.lock:
            status.state = "crashed"
            status.lines = log_tail(8).splitlines()
            status.error = (f"The engine stopped with error code {code}. The full log is in "
                            f"{html.escape(str(LOGS / 'engine.log'))}.")
        status.retry.clear()
        crash_page = SetupServer(port, status)
        if not status.retry.wait(timeout=30 * 60):
            crash_page.stop()
            if splash:
                splash.stop()
            RUNNING.unlink(missing_ok=True)
            return code
        with status.lock:
            status.error = ""
            status.state = "starting"
            status.sent_engine = 0.0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        LOGS.mkdir(parents=True, exist_ok=True)
        with open(LOGS / "launcher.log", "a", encoding="utf-8") as f:
            f.write(traceback.format_exc())
        raise
