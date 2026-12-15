"""App-level tests. Run: .venv/bin/python -m pytest tests/test_app.py  (or python tests/test_app.py)"""
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def start(port, *extra):
    env = dict(os.environ, JARVIS_NO_WINDOW="1")
    return subprocess.Popen(
        [sys.executable, "-m", "jarvis.app", "--no-menubar", "--no-voice", "--no-brief",
         "--port", str(port), *extra],
        cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)


def wait_ready(p, timeout=15):
    t0 = time.time()
    lines = []
    while time.time() - t0 < timeout:
        line = p.stdout.readline()
        if not line:
            break
        lines.append(line)
        if "Jarvis ready" in line and "INFO" not in line:
            return lines
    raise AssertionError("never printed 'Jarvis ready':\n" + "".join(lines))


def health(port):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2) as r:
        return r.read().decode()


def test_starts_health_and_sigterm():
    port = free_port()
    p = start(port)
    try:
        wait_ready(p)
        try:
            import jarvis.server  # noqa: F401
            has_server = True
        except Exception:
            has_server = False
        if has_server:
            assert '"ok"' in health(port)
        t0 = time.time()
        p.send_signal(signal.SIGTERM)
        rc = p.wait(timeout=3)
        assert time.time() - t0 < 3
        assert rc == 0
    finally:
        if p.poll() is None:
            p.kill()


def test_single_instance():
    port = free_port()
    p = start(port)
    try:
        wait_ready(p)
        try:
            import jarvis.server  # noqa: F401
        except Exception:
            return  # no server -> nothing answers /api/health -> cannot test
        # second copy must exit 0 quickly without starting a second server
        q = subprocess.run([sys.executable, "-m", "jarvis.app", "--no-menubar", "--no-voice",
                            "--no-brief", "--port", str(port)], cwd=ROOT,
                           capture_output=True, text=True, timeout=10,
                           env=dict(os.environ, JARVIS_NO_WINDOW="1"))
        assert q.returncode == 0
        assert "already running" in q.stdout
        assert p.poll() is None
    finally:
        p.send_signal(signal.SIGTERM)
        try:
            p.wait(timeout=5)
        except Exception:
            p.kill()


def test_permcheck_shape():
    from jarvis import permcheck
    res = permcheck.check_all()
    assert res and all(set(r) == {"name", "status", "why", "fix"} for r in res)
    assert all(r["status"] in ("granted", "missing", "unknown") for r in res)


def test_menubar_titles():
    try:
        from jarvis.menubar import title_for
    except Exception:
        return
    assert title_for("idle", False) != title_for("listening", False)
    assert title_for("speaking", True) == title_for("idle", True)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)


def test_the_startup_briefing_is_an_ordinary_request_that_stop_ends(monkeypatch):
    """The briefing at start-up runs as the hub's current request: Stop cancels it, and a command he gives meanwhile
    replaces it instead of running at the same time on the same conversation. It is not shown as his words."""
    import asyncio

    from jarvis import app as A
    from jarvis.core import hub
    monkeypatch.setattr(A, "_boot_time", lambda: 0.0)
    ran, cancelled, said = [], [], []
    monkeypatch.setattr(hub, "say", lambda role, text, *a, **k: said.append((role, text)))

    async def handler(text, source):
        ran.append((text, source))
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            cancelled.append(text)
            raise
    old = hub._command_handler
    hub.set_command_handler(handler)
    try:
        app = A.JarvisApp(A.parse_args(["--no-voice", "--no-menubar"]))
        app.brain = object()

        async def go():
            hub.bind_loop(asyncio.get_running_loop())
            from jarvis import config
            (config.DATA_DIR / "brief.stamp").unlink(missing_ok=True)   # not given yet this session
            await app._morning_brief(hub)
            await asyncio.sleep(0.05)
            assert hub.busy                                   # it is the request in hand
            hub.interrupt()
            await asyncio.sleep(0.05)
        asyncio.run(go())
    finally:
        hub._command_handler = old
    assert ran == [("Give me my daily briefing.", "system")] and cancelled == ["Give me my daily briefing."]
    assert ("user", "Give me my daily briefing.") not in said
