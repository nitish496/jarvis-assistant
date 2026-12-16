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
            job = asyncio.create_task(app._morning_brief(hub))
            await asyncio.sleep(0.05)
            assert hub.busy                                   # it is the request in hand
            assert not (config.DATA_DIR / "brief.stamp").exists()   # not counted as given before it is over
            hub.interrupt()
            await asyncio.wait_for(job, 2)
            assert (config.DATA_DIR / "brief.stamp").exists()       # he stopped it: not offered again this session
        asyncio.run(go())
    finally:
        hub._command_handler = old
    assert ran == [("Give me my daily briefing.", "system")] and cancelled == ["Give me my daily briefing."]
    assert ("user", "Give me my daily briefing.") not in said


def _brief_app(monkeypatch, handler, failed=lambda: False, said_part=lambda: False):
    """An app whose brain is the given handler, with the short brief recorded instead of spoken."""
    from jarvis import app as A, brief
    from jarvis.core import hub
    monkeypatch.setattr(A, "_boot_time", lambda: 0.0)
    monkeypatch.setattr(hub, "say", lambda *a, **k: None)
    short = []

    async def morning_brief():
        short.append(1)
        return ""
    monkeypatch.setattr(brief, "morning_brief", morning_brief)
    monkeypatch.setattr(hub, "_command_handler", handler)
    app = A.JarvisApp(A.parse_args(["--no-voice", "--no-menubar"]))

    class B:
        @property
        def failed(self):
            return failed()

        @property
        def said_part(self):
            return said_part()
    app.brain = B()
    from jarvis import config
    (config.DATA_DIR / "brief.stamp").unlink(missing_ok=True)
    return app, hub, short, config.DATA_DIR / "brief.stamp"


def test_the_briefing_never_cuts_off_his_own_long_request(monkeypatch):
    import asyncio
    ran = []

    async def handler(text, source):
        ran.append(text)
        await asyncio.sleep(10)
    app, hub, short, stamp = _brief_app(monkeypatch, handler)
    app.BRIEF_WAIT = 1

    async def go():
        hub.bind_loop(asyncio.get_running_loop())
        hub.submit("research something long", "voice")
        await asyncio.sleep(0)
        await asyncio.wait_for(app._morning_brief(hub), 5)
        assert hub.busy                                       # his request still running
        hub.interrupt(announce=False)
        await asyncio.sleep(0.05)
    asyncio.run(go())
    assert ran == ["research something long"] and not stamp.exists() and not short


def test_a_failed_briefing_falls_back_to_the_short_one(monkeypatch):
    import asyncio

    async def handler(text, source):
        return None                                           # the brain said "no key" / "no internet" itself
    app, hub, short, stamp = _brief_app(monkeypatch, handler, failed=lambda: True)

    async def go():
        hub.bind_loop(asyncio.get_running_loop())
        await asyncio.wait_for(app._morning_brief(hub), 5)
    asyncio.run(go())
    assert short == [1]


def test_a_briefing_his_command_replaced_is_given_after_it(monkeypatch):
    import asyncio
    ran = []

    async def handler(text, source):
        ran.append(text)
        await asyncio.sleep(0.2)
    app, hub, short, stamp = _brief_app(monkeypatch, handler)

    async def go():
        hub.bind_loop(asyncio.get_running_loop())
        job = asyncio.create_task(app._morning_brief(hub))
        await asyncio.sleep(0.05)
        hub.submit("open Safari", "voice")                    # replaces the briefing
        await asyncio.sleep(0.05)
        assert not stamp.exists()
        await asyncio.wait_for(job, 5)
    asyncio.run(go())
    assert ran == ["Give me my daily briefing.", "open Safari", "Give me my daily briefing."]
    assert stamp.exists() and not short


def test_the_briefing_waits_for_speech_and_never_cuts_it_off(monkeypatch):
    """A reminder being said at login: the briefing waits until it is over and does not stop it."""
    import asyncio
    ran, stopped = [], []

    async def handler(text, source):
        ran.append(text)
    app, hub, short, stamp = _brief_app(monkeypatch, handler)
    monkeypatch.setattr(hub, "_stop_hooks", [lambda: stopped.append(1)])

    async def go():
        hub.bind_loop(asyncio.get_running_loop())
        hub.state = "speaking"
        job = asyncio.create_task(app._morning_brief(hub))
        await asyncio.sleep(1.5)
        assert ran == [] and stopped == []
        hub.state = "idle"
        await asyncio.wait_for(job, 5)
    asyncio.run(go())
    assert ran == ["Give me my daily briefing."] and stopped == [] and stamp.exists()


def test_a_request_jarvis_makes_himself_leaves_a_waiting_question_alone():
    import asyncio
    from jarvis.core import hub

    async def go():
        hub.bind_loop(asyncio.get_running_loop())
        old = hub._command_handler

        async def handler(text, source):
            return None
        hub.set_command_handler(handler)
        fut = asyncio.get_running_loop().create_future()
        hub._pending["q1"] = fut                                  # a standing job is asking him something
        try:
            task = hub.submit("Give me my daily briefing.", "system", show=False)
            assert task is None                                    # does not start next to the open question
            assert not fut.done()                                  # and does not refuse or expire it
        finally:
            hub._pending.pop("q1", None)
            hub._command_handler = old
    asyncio.run(go())


def test_a_briefing_that_crashes_uses_the_short_one_and_is_not_marked_given(monkeypatch):
    import asyncio

    async def handler(text, source):
        raise RuntimeError("the local model check blew up")
    app, hub, short, stamp = _brief_app(monkeypatch, handler)

    async def go():
        hub.bind_loop(asyncio.get_running_loop())
        await asyncio.wait_for(app._morning_brief(hub), 5)
    asyncio.run(go())
    assert short == [1] and not stamp.exists()


def test_an_open_conversation_window_does_not_stop_the_briefing_waiting_forever():
    from jarvis.core import Hub
    h = Hub()
    h.set_state("listening")
    assert h.quiet                                         # nothing running, nothing said, no question open
    h.set_state("speaking")
    assert not h.quiet


def test_a_briefing_cut_off_part_way_is_not_followed_by_the_short_one(monkeypatch):
    """Half the briefing and the error line were already heard: a second, short briefing would be one too many."""
    import asyncio

    async def handler(text, source):
        return None
    app, hub, short, stamp = _brief_app(monkeypatch, handler, failed=lambda: True, said_part=lambda: True)

    async def go():
        hub.bind_loop(asyncio.get_running_loop())
        await asyncio.wait_for(app._morning_brief(hub), 5)
    asyncio.run(go())
    assert not short and stamp.exists()


def test_a_question_that_comes_up_as_the_briefing_starts_is_waited_for(monkeypatch):
    """submit refuses while a question waits; that is not a failure, so the short brief is not spoken over it."""
    import asyncio
    ran = []

    async def handler(text, source):
        ran.append(text)
    app, hub, short, stamp = _brief_app(monkeypatch, handler)
    app.BRIEF_WAIT = 2
    real = hub.submit
    calls = []

    def submit(text, source="typed", show=True):
        calls.append(text)
        if len(calls) == 1:                                   # a standing job asks just before the briefing starts
            hub._pending["q"] = object()
            asyncio.get_running_loop().call_later(0.3, hub._pending.clear)
            return None
        return real(text, source, show)
    monkeypatch.setattr(hub, "submit", submit)

    async def go():
        hub.bind_loop(asyncio.get_running_loop())
        await asyncio.wait_for(app._morning_brief(hub), 5)
    asyncio.run(go())
    assert ran == ["Give me my daily briefing."] and not short and stamp.exists()


def test_a_voice_cut_in_waits_for_the_spoken_command_then_briefs(monkeypatch):
    """Speaking over the briefing stops it before his words are transcribed: it is given after his command."""
    import asyncio
    ran = []

    async def handler(text, source):
        ran.append(text)
        await asyncio.sleep(0.3)
    app, hub, short, stamp = _brief_app(monkeypatch, handler)
    app.BRIEF_CUT_WAIT = 3

    async def go():
        hub.bind_loop(asyncio.get_running_loop())
        job = asyncio.create_task(app._morning_brief(hub))
        await asyncio.sleep(0.05)
        hub.interrupt(announce=False)                          # he spoke over it; words still being heard
        await asyncio.sleep(1.2)
        assert not stamp.exists()
        hub.submit("what's the weather", "voice")
        await asyncio.wait_for(job, 8)
    asyncio.run(go())
    assert ran == ["Give me my daily briefing.", "what's the weather", "Give me my daily briefing."]
    assert stamp.exists() and not short
