"""Turn the screen-edge glow on or off.

The glow process is started once (at Jarvis start, or on first use) and stays running. Turning it off
does not hide it at once: it waits a short grace period, so several screen steps in a row keep one
continuous glow instead of flashing between them. The window itself fades in and out.
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading

from jarvis import config
from jarvis.glow import FLAG, PID

GRACE_SECONDS = 2.0          # keep glowing this long after the last screen step
_proc: subprocess.Popen | None = None
_off_timer: threading.Timer | None = None
_lock = threading.Lock()


def _alive() -> bool:
    try:
        os.kill(int(PID.read_text()), 0)
        return True
    except (OSError, ValueError):
        return False


def warm() -> None:
    """Start the glow process now (no glow shown), so the first screen step has no start-up wait."""
    global _proc
    with _lock:
        if _alive() or (_proc is not None and _proc.poll() is None):
            return
        try:
            _proc = subprocess.Popen([sys.executable, "-m", "jarvis.glow"], cwd=str(config.ROOT),
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            _proc = None


def on() -> None:
    global _off_timer
    with _lock:
        if _off_timer is not None:
            _off_timer.cancel()
            _off_timer = None
    try:
        FLAG.touch()
    except Exception:
        return
    warm()


def off() -> None:
    """Start fading out after the grace period (cancelled if the glow is turned on again)."""
    global _off_timer

    def hide() -> None:
        try:
            FLAG.unlink(missing_ok=True)
        except Exception:
            pass

    with _lock:
        if _off_timer is not None:
            _off_timer.cancel()
        _off_timer = threading.Timer(GRACE_SECONDS, hide)
        _off_timer.daemon = True
        _off_timer.start()
