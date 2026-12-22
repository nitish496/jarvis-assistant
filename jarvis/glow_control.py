"""Turn the screen-edge glow on while Jarvis works on the screen, and off when it stops.

The glow is shown only while a heartbeat keeps refreshing its flag file. This thread touches the flag
every second while at least one screen-using tool is running, and stops when none is. The glow process
hides the border when the flag is not refreshed for a few seconds, so a crash or restart can never leave
the border stuck on. The glow process itself is started at Jarvis launch and stays running (idle, nothing
shown).
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading

from jarvis import config
from jarvis.glow import FLAG, PID

HEARTBEAT_SECONDS = 1.0
_proc: subprocess.Popen | None = None
_lock = threading.Lock()
_active = 0                      # screen tools running right now
_beat: threading.Event | None = None


def _alive() -> bool:
    try:
        pid = int(PID.read_text())
        os.kill(pid, 0)
    except (OSError, ValueError):
        return False
    # After a crash or a reboot the number may belong to another program by now: check that it is really the glow.
    try:
        return "jarvis.glow" in subprocess.run(["ps", "-ww", "-p", str(pid), "-o", "command="], capture_output=True,
                                               text=True, timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        return True                       # cannot tell: do not start a second one


def warm(clear: bool = True) -> None:
    """Start the glow process (shows nothing). Also clears any flag a previous run left behind."""
    global _proc
    with _lock:
        if clear and _active == 0:            # never wipe the flag of a screen tool that is running now
            try:
                FLAG.unlink(missing_ok=True)
            except OSError:
                pass
        # poll() first: it reaps a glow child that exited on its own (a zombie still passes os.kill(pid, 0))
        if _proc is not None and _proc.poll() is not None:
            _proc = None
            try:
                PID.unlink(missing_ok=True)
            except OSError:
                pass
        if _proc is not None or _alive():
            return
        try:
            _proc = subprocess.Popen([sys.executable, "-m", "jarvis.glow"], cwd=str(config.ROOT),
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            _proc = None


def _beat_loop(stop: threading.Event) -> None:
    while not stop.wait(HEARTBEAT_SECONDS):
        try:
            FLAG.touch()
        except OSError:
            pass


def on() -> None:
    """A screen-using tool started. The glow goes on and stays on until every such tool has finished."""
    global _active, _beat
    with _lock:
        _active += 1
        if _beat is None:
            _beat = threading.Event()
            threading.Thread(target=_beat_loop, args=(_beat,), daemon=True, name="glow-heartbeat").start()
    try:
        FLAG.touch()
    except OSError:
        return
    warm(clear=False)


def off() -> None:
    """A screen-using tool finished. When none is left, the heartbeat stops and the glow fades out."""
    global _active, _beat
    with _lock:
        _active = max(0, _active - 1)
        if _active == 0 and _beat is not None:
            _beat.set()
            _beat = None
            try:
                FLAG.unlink(missing_ok=True)      # nothing working now: remove the flag so it cannot linger
            except OSError:
                pass
