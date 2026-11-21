"""Turn the screen-edge glow on or off. Starts the glow process when it is first needed."""
from __future__ import annotations

import os
import subprocess
import sys

from jarvis import config
from jarvis.glow import FLAG, PID

_proc: subprocess.Popen | None = None


def _alive() -> bool:
    try:
        pid = int(PID.read_text())
        os.kill(pid, 0)
        return True
    except (OSError, ValueError):
        return False


def on() -> None:
    global _proc
    try:
        FLAG.touch()
        if not _alive() and (_proc is None or _proc.poll() is not None):
            _proc = subprocess.Popen([sys.executable, "-m", "jarvis.glow"], cwd=str(config.ROOT),
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


def off() -> None:
    try:
        FLAG.unlink(missing_ok=True)
    except Exception:
        pass
