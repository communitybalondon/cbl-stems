"""M6: the packaged app's pieces (quit/restart, songs folder, launcher, build checks)."""

import importlib.util
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cbl_stems import paths
from cbl_stems.jobs import JobManager

ROOT = Path(__file__).resolve().parents[1]


def load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def client(home):
    from cbl_stems.server import create_app

    app = create_app(JobManager(run_fn=lambda *a: ""))
    with TestClient(app) as c:
        c.app_ = app
        yield c


def test_quit_and_restart(client, monkeypatch):
    assert client.post("/api/quit", json={}).json()["ok"]
    assert client.app_.state.exit_code == 0
    assert client.post("/api/quit", json={"restart": True}).status_code == 400   # only in the app
    monkeypatch.setenv("CBL_STEMS_PACKAGED", "1")
    assert client.post("/api/quit", json={"restart": True}).status_code == 200
    assert client.app_.state.exit_code == 3


def test_songs_folder_setting(client, monkeypatch, tmp_path):
    assert client.put("/api/settings", json={"library": str(tmp_path / "x")}).status_code == 400  # not packaged
    monkeypatch.setenv("CBL_STEMS_PACKAGED", "1")
    assert client.put("/api/settings", json={"library": "relative/path"}).status_code == 400
    r = client.put("/api/settings", json={"library": str(tmp_path / "Songs")})
    assert r.status_code == 200 and r.json()["library"] == str(tmp_path / "Songs")
    assert (tmp_path / "Songs").is_dir()
    info = client.get("/api/info").json()
    assert info["packaged"] and info["settings"]["library"] == str(tmp_path / "Songs")
    assert client.put("/api/settings", json={"welcome_done": True}).json()["welcome_done"] is True


def test_models_and_settings_can_live_elsewhere(home, monkeypatch, tmp_path):
    monkeypatch.setenv("CBL_STEMS_MODELS", str(tmp_path / "m"))
    monkeypatch.setenv("CBL_STEMS_SETTINGS", str(tmp_path / "s.json"))
    assert paths.models_dir() == tmp_path / "m" and (tmp_path / "m").is_dir()
    from cbl_stems import settings

    settings.save({"device": "cpu"})
    assert (tmp_path / "s.json").is_file()


def test_launcher_picks_pytorch_and_knows_when_to_set_up(monkeypatch, tmp_path):
    monkeypatch.setenv("CBL_STEMS_SUPPORT", str(tmp_path / "support"))
    launcher = load("cbl_launcher", "packaging/launcher.py")
    launcher.CODE.mkdir(parents=True)
    (launcher.CODE / "uv.lock").write_text((ROOT / "uv.lock").read_text())
    (launcher.CODE / "build.json").write_text('{"version": "dev", "build_id": "dev"}')  # as setup() copies it
    v = launcher.locked_torch_version()
    assert v[0].isdigit() and "+" not in v
    assert launcher.needs_setup()                      # nothing installed yet
    py = launcher.env_python()
    py.parent.mkdir(parents=True)
    py.write_text("")
    launcher.STAMP.write_text(launcher.wanted_stamp())
    assert not launcher.needs_setup()
    launcher.STAMP.write_text("an older build|default")
    assert launcher.needs_setup()                      # an update: set up again
    assert launcher.songs_dir() == launcher.documents_dir() / "CBL Stems"
    launcher.SETTINGS.write_text('{"library": "/somewhere/else"}')
    assert launcher.songs_dir() == Path("/somewhere/else")


def test_build_checks_the_lock(monkeypatch, tmp_path):
    build = load("cbl_build", "packaging/build.py")
    for built in ("web", "web_player"):
        (tmp_path / "src/cbl_stems" / built).mkdir(parents=True)
        (tmp_path / "src/cbl_stems" / built / "index.html").write_text("x")
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "1.0"\ndependencies = [\n  "torch>=2.6",\n  "new_thing>=1",\n]\n')
    lock = ('[[package]]\nname = "cbl-stems"\nversion = "1.0"\n\n[package.metadata]\nrequires-dist = [\n'
            '    { name = "torch", specifier = ">=2.6" },\n]\n')
    (tmp_path / "uv.lock").write_text(lock)
    monkeypatch.setattr(build, "ROOT", tmp_path)
    with pytest.raises(SystemExit, match="new-thing"):
        build.check_lock()
    (tmp_path / "uv.lock").write_text(lock.replace("},\n]", '},\n    { name = "new-thing", specifier = ">=1" },\n]'))
    build.check_lock()


def test_closing_the_last_window_quits_after_a_grace_and_never_mid_job():
    from cbl_stems.server import PageWatch

    w = PageWatch()
    assert not w.should_quit(100, busy=False)            # no window has opened yet: keep waiting
    w.opened()
    w.opened()
    w.closed(100)
    assert not w.should_quit(200, busy=False)            # one window still open
    w.closed(100)
    assert not w.should_quit(105, busy=False)            # within the grace (a reload reconnects)
    assert w.should_quit(111, busy=False)
    assert not w.should_quit(111, busy=True)             # a separation is running: let it finish
    w.opened()                                           # reopened in time: stay
    assert not w.should_quit(500, busy=False)


def test_the_newest_window_is_the_active_one():
    from cbl_stems.server import PageWatch

    w = PageWatch()
    w.opened("tab")
    assert w.active == "tab"
    w.opened("window")                                   # opened later: takes over
    assert w.active == "window"
    w.opened("tab")                                      # the old tab reconnecting doesn't take it back
    assert w.active == "window"
    v = w.version
    w.claim("tab")                                       # "Use it here"
    assert w.active == "tab" and w.version > v


def test_the_events_stream_counts_open_pages(home):
    """Over a real connection: a page opening /api/events counts as open until it goes away."""
    import http.client
    import socket
    import threading
    import time

    import uvicorn

    from cbl_stems.server import create_app

    app = create_app(JobManager(run_fn=lambda *a: ""))
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    pages = app.state.pages
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/api/events")
        resp = conn.getresponse()
        assert resp.readline() == b"event: active\n"         # which window is the active one,
        assert resp.readline().startswith(b"data:")
        assert pages.open == 1 and pages.seen
        conn.sock.shutdown(socket.SHUT_RDWR)                   # the window closes
        conn.close()
        for _ in range(60):
            if pages.open == 0:
                break
            time.sleep(0.05)
        assert pages.open == 0 and pages.closed_at is not None
    finally:
        server.should_exit = True


def test_launcher_opens_an_app_window(monkeypatch, tmp_path):
    monkeypatch.setenv("CBL_STEMS_SUPPORT", str(tmp_path / "support"))
    launcher = load("cbl_launcher2", "packaging/launcher.py")
    cmd = launcher.window_command("/x/chrome", "http://127.0.0.1:8765/")
    assert cmd[1] == "--app=http://127.0.0.1:8765/" and any(c.startswith("--user-data-dir=") for c in cmd)
    monkeypatch.setattr(launcher, "MAC", True)          # on a Mac: through `open`, as its own app
    cmd = launcher.window_command("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "http://x/")
    assert cmd[:5] == ["open", "-n", "-a", "/Applications/Google Chrome.app", "--args"] and "--app=http://x/" in cmd
    monkeypatch.setattr(launcher, "MAC", False)
    launcher.SUPPORT.mkdir(parents=True)
    assert launcher.wants_app_window()                   # the default
    launcher.SETTINGS.write_text('{"app_window": false}')
    assert not launcher.wants_app_window()
    opened = []
    monkeypatch.setattr(launcher.webbrowser, "open", opened.append)
    launcher.open_browser("http://127.0.0.1:8765/", 8765)  # not wanted: a normal tab
    assert opened == ["http://127.0.0.1:8765/"]
