"""Jarvis entry point:  python -m jarvis.app [--no-voice] [--no-menubar] [--no-brief] [--open] [--port N]

Main thread = rumps menu bar (AppKit run loop). A background thread runs the asyncio loop
that hosts server -> brain -> voice. With --no-menubar the loop runs on the main thread.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import logging.handlers
import os
import signal
import sys
import threading
import time
import urllib.request
from pathlib import Path

log = logging.getLogger("jarvis.app")
LOG_DIR = Path(os.path.expanduser("~/Library/Logs/Jarvis"))


def parse_args(argv=None):
    p = argparse.ArgumentParser(prog="jarvis.app", description="Jarvis voice assistant")
    p.add_argument("--no-voice", action="store_true", help="do not start the voice part (mic, wake word, speech)")
    p.add_argument("--no-menubar", action="store_true", help="headless: run the asyncio loop on the main thread")
    p.add_argument("--no-brief", action="store_true", help="skip the morning brief")
    p.add_argument("--open", action="store_true", help="open the dashboard window at start")
    p.add_argument("--port", type=int, default=None, help="dashboard port (default 8765 or JARVIS_PORT)")
    from jarvis import __version__
    p.add_argument("--version", action="version", version=f"Jarvis {__version__}")
    return p.parse_args(argv)


def setup_logging() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for h in list(root.handlers):
        root.removeHandler(h)
    fh = logging.handlers.RotatingFileHandler(LOG_DIR / "jarvis.log", maxBytes=1_000_000, backupCount=3)
    fh.setFormatter(fmt)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    root.addHandler(fh)
    root.addHandler(sh)


def health_ok(port: int, timeout: float = 1.0) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=timeout) as r:
            return r.status == 200 and b'"ok"' in r.read()
    except Exception:
        return False


class JarvisApp:
    def __init__(self, args) -> None:
        self.args = args
        self.loop: asyncio.AbstractEventLoop | None = None
        self.runner = None
        self.brain = None
        self.voice = None
        self.ready = threading.Event()
        self.stopped = threading.Event()
        self._stop_async: asyncio.Event | None = None
        self.started: dict[str, bool] = {}

    # ---------------------------------------------------------------- startup
    async def _start_parts(self) -> None:
        from jarvis import config
        from jarvis.core import hub

        from jarvis import jobs
        try:
            if jobs.recover():
                log.info("jobs: marked unfinished jobs from before the restart as interrupted")
        except Exception as e:
            log.warning("jobs: could not recover: %r", e)

        try:
            from jarvis.server import start_server
            self.runner = await start_server()
            self.started["server"] = True
            log.info("server: dashboard at %s", config.DASHBOARD_URL)
        except Exception as e:
            self.started["server"] = False
            log.error("server part NOT running: %r", e)

        try:
            from jarvis.brain import BrainHost
            self.brain = BrainHost(restore=True)
            self.brain.attach()
            self.started["brain"] = True
            log.info("brain: attached")
        except Exception as e:
            self.started["brain"] = False
            log.error("brain part NOT running: %r", e)

        if self.args.no_voice:
            log.info("voice: skipped (--no-voice)")
        else:
            try:
                from jarvis.voice.controller import VoiceController
                self.voice = VoiceController()
                self.voice.start()
                self.started["voice"] = True
                if self.brain is not None:
                    self.brain.speak = lambda t: self.voice.speaker.speak(t)   # looked up each time, so a new voice takes over
                from jarvis import voices
                voices.on_change = self._swap_voice
                log.info("voice: started")
            except Exception as e:
                self.started["voice"] = False
                log.error("voice part NOT running (app continues): %r", e)
                try:
                    hub.activity(f"Voice unavailable: {e}", "error")
                except Exception:
                    pass

        try:
            from jarvis import glow_control
            glow_control.warm()                  # the screen-edge glow process, ready before first use
        except Exception as e:
            log.info("glow not started: %r", e)

        await self._report_permissions(hub)

    async def _report_permissions(self, hub) -> None:
        try:
            from jarvis import permcheck
            res = await asyncio.get_running_loop().run_in_executor(None, permcheck.check_all)
            self.perm_results = res
            for r in res:
                if r["status"] == "missing":
                    hub.activity(f"Permission missing: {r['name']}. {r['fix']}", "warn")
                    log.warning("permission missing: %s", r["name"])
            log.info("permissions: %s", ", ".join(f"{r['name']}={r['status']}" for r in res))
        except Exception as e:
            log.error("permission check failed: %r", e)

    async def _morning_brief(self, hub) -> None:
        try:
            from jarvis.brief import morning_brief
        except Exception as e:
            log.error("brief part missing: %r", e)
            return
        from jarvis import config
        marker = config.DATA_DIR / "brief.stamp"
        try:  # once per login session: skip if a brief was given since this boot
            boot = _boot_time()
            if marker.exists() and marker.stat().st_mtime > boot:
                log.info("brief: already given this session")
                return
        except Exception:
            pass
        # The full briefing (calendar, mail, weather, world and AI news) comes from the model.
        # If that is not possible, fall back to the short offline one built from the task list.
        if self.brain is not None and not os.getenv("JARVIS_SHORT_BRIEF"):
            outcome = await self._full_brief(hub, marker)
            if outcome != "failed":
                return
            log.error("full briefing failed, using the short one")
        try:
            text = await morning_brief()
        except Exception as e:
            log.error("morning brief failed: %r", e)
            return
        if not text:
            return
        try:
            marker.write_text(str(time.time()))
        except Exception:
            pass
        hub.activity("Morning brief")
        hub.emit("transcript", role="jarvis", text=text, source="voice", final=True)
        if self.voice is not None:
            try:
                self.voice.speaker.speak(text)
            except Exception as e:
                log.error("could not speak brief: %r", e)

    BRIEF_CUT_WAIT = 12                     # seconds for a spoken command to arrive after a voice cut-in
    BRIEF_WAIT = 1800                     # seconds to wait for his own request to finish before briefing
    BRIEF_TRIES = 2                       # a briefing his command replaced is given again once, afterwards

    async def _full_brief(self, hub, marker) -> str:
        """The model's briefing, as an ordinary hub request: Stop ends it, and a command he gives meanwhile replaces it
        instead of running beside it on the same conversation. Returns 'done', 'skipped' or 'failed'. The marker is
        written only once the briefing is over (given, or stopped by him), never before."""
        tries = refused = 0
        while tries < self.BRIEF_TRIES:
            for _ in range(self.BRIEF_WAIT):       # he is already asking for something: brief after it, never over it
                if hub.quiet:                       # also never over a reminder being said or a question waiting
                    break
                await asyncio.sleep(1)
            else:
                log.info("brief: still busy, skipped")
                return "skipped"
            hub.activity("Daily briefing")
            started = time.monotonic()
            task = hub.submit("Give me my daily briefing.", "system", show=False)
            if task is None:
                refused += 1
                if not hub.quiet and refused <= 3:
                    continue                        # a question came up just now: wait for it to be answered
                return "failed"
            tries += 1
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                if not task.cancelled():
                    raise                           # Jarvis itself is shutting down
            except Exception:  # noqa: BLE001 - the hub reports it; the short brief takes over
                return self._failed_brief(marker)
            if task.cancelled() or getattr(task, "cut", False):
                # A voice cut-in stops the briefing before his words are even heard, so wait a little for the
                # command that may follow: a new request means "after this", none means he said stop. A real
                # Stop (the button, "Jarvis, stop") needs no wait.
                # A command he gave since the briefing started counts even if it already finished between checks.
                deadline = 0 if getattr(hub, "stopped_at", 0) >= started else time.monotonic() + self.BRIEF_CUT_WAIT
                while time.monotonic() < deadline:
                    if hub.busy or getattr(hub, "submitted_at", 0) >= started:
                        break
                    await asyncio.sleep(0.1)
                if hub.busy or getattr(hub, "submitted_at", 0) >= started:
                    continue                        # his command replaced it: give it after that one
                self._stamp(marker)                 # he said stop: he does not want it now
                return "done"
            if getattr(self.brain, "failed", False) or getattr(task, "error", None) is not None:
                return self._failed_brief(marker)
            self._stamp(marker)
            return "done"
        return "skipped"

    def _failed_brief(self, marker) -> str:
        """A briefing that broke before saying anything is replaced by the short one. One that broke part way has
        already been heard, with the error after it: a second, short briefing on top would be one too many."""
        if getattr(self.brain, "said_part", False):
            self._stamp(marker)
            return "done"
        return "failed"

    @staticmethod
    def _stamp(marker) -> None:
        try:
            marker.write_text(str(time.time()))
        except OSError:
            pass

    def _swap_voice(self) -> None:
        """A new voice was picked: replace the speaker now, no restart."""
        if self.voice is None:
            return
        try:
            from jarvis.core import hub
            from jarvis.voice.controller import make_speaker
            old = self.voice.speaker
            new = make_speaker(hub)
            self.voice.speaker = new
            if old.stop in hub._stop_hooks:     # the old voice must not stay hooked to every Stop
                hub._stop_hooks.remove(old.stop)
            try:
                old.stop()
            except Exception:  # noqa: BLE001
                pass
        except Exception as e:  # noqa: BLE001
            log.error("could not switch voice: %r", e)

    async def run(self) -> None:
        from jarvis.core import hub
        self.loop = asyncio.get_running_loop()
        hub.bind_loop(self.loop)
        self._stop_async = asyncio.Event()
        try:
            from jarvis import recipes
            if recipes.move_old():                   # recipes an older version saved in the app's skills folder
                log.info("Moved saved recipes to %s", recipes.DIR)
        except Exception as e:                       # never let old files stop Jarvis from starting
            log.warning("Could not move old recipes: %r", e)
        await self._start_parts()
        print("Jarvis ready", flush=True)
        log.info("Jarvis ready (%s)", self.started)
        self.ready.set()
        dashboard = self.started.get("server", True)
        if not dashboard:
            self._no_dashboard(hub)
        if self.args.open and dashboard:
            self.open_window()
        if not self.args.no_brief:
            self._brief_job = asyncio.create_task(self._morning_brief(hub))
        from jarvis import mailwatch
        self._mailwatch = asyncio.create_task(mailwatch.run(hub))
        from jarvis import standing
        self._standing = asyncio.create_task(standing.loop(hub))      # new mail that needs him is spoken
        if dashboard:
            self._start_notch()                    # it shows the dashboard's own page
        from jarvis import chatlog
        try:
            chatlog.prune()
        except Exception as e:  # noqa: BLE001
            log.error("chat prune: %r", e)
        from jarvis import memory
        try:
            memory.prune()                              # let go of notes nobody has needed for a year
        except Exception as e:  # noqa: BLE001
            log.error("memory prune: %r", e)
        from jarvis import agents
        agents.say_later(20)                            # how a job ended, if a restart came before it could be said
        from jarvis import tabs
        self._tabs = asyncio.create_task(tabs.sweep_forever())   # close the tabs Jarvis opened
        from jarvis import reminders
        self._reminders = asyncio.create_task(reminders.run(hub))   # speak reminders when they are due
        from jarvis import phone
        self._phone = asyncio.create_task(phone.listen(hub))         # answers and news from the phone
        from jarvis import away
        self._away = asyncio.create_task(away.run(hub))                # away mode: draft replies, hold them
        if self.brain is not None and hasattr(self.brain, "switch"):
            from jarvis import netwatch
            from jarvis.ollama_brain import ollama_ready
            self._net = asyncio.create_task(netwatch.run(
                hub, self.brain.switch, ollama_ready, lambda t: self.voice.speaker.speak(t) if self.voice else None))
        from jarvis import batterywatch
        self._battery = asyncio.create_task(batterywatch.run(
            hub, lambda t: self.voice.speaker.speak(t) if self.voice else None))
        from jarvis import winddown
        self._winddown = asyncio.create_task(winddown.run(
            hub, lambda t: self.voice.speaker.speak(t) if self.voice else None))
        from jarvis import suggestions
        self._suggestions = asyncio.create_task(suggestions.run(hub))   # a few useful offers, found without a model
        await self._stop_async.wait()
        await self._shutdown()

    async def _shutdown(self) -> None:
        log.info("shutting down")
        if self.voice is not None:
            try:
                self.voice.stop()
            except Exception as e:
                log.error("voice.stop: %r", e)
        if self.runner is not None:
            try:
                from jarvis.server import stop_server
                await asyncio.wait_for(stop_server(self.runner), 2.0)
            except Exception as e:
                log.error("stop_server: %r", e)
        _clear_pid()
        self.stopped.set()

    # ---------------------------------------------------------------- controls (thread-safe)
    def request_stop(self) -> None:
        if self.loop and self._stop_async:
            self.loop.call_soon_threadsafe(self._stop_async.set)
        else:
            self.stopped.set()

    def _start_notch(self) -> None:
        """Jarvis in the MacBook notch (notch/JarvisNotch.app, built by scripts/build_notch.sh).
        JARVIS_NOTCH=off leaves it out. On start, any old notch is replaced by this build, and a watchdog
        brings it back within 20 seconds if it quits or crashes."""
        if os.getenv("JARVIS_NOTCH", "on").lower() in ("off", "0", "no", "false"):
            return
        app = Path(__file__).resolve().parent.parent / "notch" / "JarvisNotch.app"
        if not app.exists():
            log.info("notch: not built (scripts/build_notch.sh)")
            return
        import subprocess
        import threading
        import time as _t
        pattern = "JarvisNotch.app/Contents/MacOS/JarvisNotch"

        def running() -> bool:
            try:
                return subprocess.run(["pgrep", "-f", pattern], capture_output=True).returncode == 0
            except Exception:  # noqa: BLE001
                return False

        def launch(replace: bool = False) -> None:
            try:
                if replace:
                    subprocess.run(["pkill", "-f", pattern], capture_output=True)
                    _t.sleep(1.0)
                subprocess.Popen(["open", "-g", str(app)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception as e:  # noqa: BLE001
                log.error("notch: %r", e)

        launch(replace=True)                           # always this build, never a stale one

        def watch() -> None:
            while True:
                _t.sleep(20)
                if not running():
                    log.info("notch: not running; starting it again")
                    launch()

        threading.Thread(target=watch, name="notch-watchdog", daemon=True).start()

    def _no_dashboard(self, hub) -> None:
        """The dashboard's server could not start: say so aloud, since a login or Dock start shows no log."""
        from jarvis import config
        log.error("The dashboard could not start, so questions cannot be shown on screen. Port %s may belong to another "
                  "program: close it, or start with scripts/run.sh --port 8800", config.PORT)
        hub.emit("announce", text=f"I could not start my dashboard. Another program may be using port {config.PORT}.")

    def open_window(self) -> None:
        if not self.started.get("server", True):     # whatever holds the port is not Jarvis: do not show its page
            log.error("not opening the dashboard: its server did not start")
            return
        try:
            from jarvis.window import open_window
            open_window()
        except Exception as e:
            log.error("could not open window: %r", e)

    def start_loop_thread(self) -> threading.Thread:
        def target():
            try:
                asyncio.run(self.run())
            except Exception:
                log.exception("asyncio loop crashed")
            finally:
                self.stopped.set()
        t = threading.Thread(target=target, name="jarvis-loop", daemon=True)
        t.start()
        return t


def _boot_time() -> float:
    import subprocess, re
    out = subprocess.run(["sysctl", "-n", "kern.boottime"], capture_output=True, text=True).stdout
    m = re.search(r"sec = (\d+)", out)
    return float(m.group(1)) if m else 0.0


def main(argv=None) -> int:
    args = parse_args(argv)
    if args.port:
        os.environ["JARVIS_PORT"] = str(args.port)   # must be set before jarvis.config is imported
    setup_logging()
    from jarvis import config

    if health_ok(config.PORT):
        log.info("Jarvis already running on port %s; opening the dashboard", config.PORT)
        try:
            from jarvis.window import open_window
            open_window()
        except Exception as e:
            log.error("could not open window: %r", e)
        return 0

    _mark_running(config.DATA_DIR)
    app = JarvisApp(args)

    def _sig(signum, _frame):
        log.info("signal %s received", signum)
        app.request_stop()
        # headless mode: main thread is just waiting; menubar mode: ask rumps to quit
        try:
            import rumps
            rumps.quit_application()
        except Exception:
            pass

    signal.signal(signal.SIGTERM, _sig)
    signal.signal(signal.SIGINT, _sig)

    if args.no_menubar:
        try:
            asyncio.run(_headless(app))
        except KeyboardInterrupt:
            pass
        return 0

    app.start_loop_thread()
    try:
        from jarvis.menubar import run_menubar
    except Exception as e:
        log.error("menubar unavailable (%r); running headless", e)
        return _wait_headless(app)
    try:
        run_menubar(app)        # blocks on the main thread until Quit
    except Exception:
        log.exception("menubar crashed; running headless")
        return _wait_headless(app)
    app.request_stop()
    app.stopped.wait(4)
    return 0


def _mark_running(folder: Path) -> None:
    """Leave our pid (app.<pid>.pid: one file per Jarvis, whatever port it uses) where `backup restore` can see
    that Jarvis is running."""
    import atexit
    global _PID_FILE
    from jarvis import backup
    f = Path(folder) / f"app.{os.getpid()}.pid"
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        backup._app_alive(folder)          # sweeps the files of Jarvises that died without cleaning up
        f.write_text(f"{os.getpid()}\n{backup._command_line(os.getpid()).strip()}")
    except OSError as e:
        log.warning("Could not write %s (%r): a restore of a backup cannot tell that Jarvis is running", f, e)
        return
    _PID_FILE = f
    atexit.register(_clear_pid)


_PID_FILE: Path | None = None


def _clear_pid() -> None:
    """Quitting from the menu bar ends the process without running atexit, so _shutdown calls this too."""
    try:
        if _PID_FILE is not None:
            _PID_FILE.unlink()
    except OSError:
        pass


def _wait_headless(app: JarvisApp) -> int:
    while not app.stopped.wait(0.2):
        pass
    return 0


async def _headless(app: JarvisApp) -> None:
    loop = asyncio.get_running_loop()
    for s in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(s, app.request_stop)
    await app.run()


if __name__ == "__main__":
    sys.exit(main())
