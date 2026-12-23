"""Light mode: the same Jarvis with less work, for machines that would run hot.

"auto" (the default) turns it on for an Intel Mac, for four processor threads or fewer, for less than 8 GB of
memory, and on any Mac for as long as macOS says it is hot or in Low Power Mode. "on" and "off" fix it.
Nothing is switched off by it. It means fewer pictures a second and no blur on the dashboard, two processor threads
for the voice, and slower checks that nobody waits for.
"""
from __future__ import annotations

import os
import platform
import sys
import threading
import time

from jarvis import settings

MODES = ("auto", "on", "off")
HOT_EVERY = 5.0                       # seconds an answer from macOS is kept
_hot = {"t": 0.0, "v": False}
_weak: bool | None = None
_lock = threading.Lock()


def intel_mac() -> bool:
    return sys.platform == "darwin" and platform.machine() == "x86_64"


def weak() -> bool:
    """A machine that small jobs already keep busy. It cannot change while Jarvis runs, so it is worked out once."""
    global _weak
    if _weak is None:
        _weak = intel_mac() or (os.cpu_count() or 4) <= 4
        try:
            import psutil
            _weak = _weak or psutil.virtual_memory().total < 7.5 * 2 ** 30
        except ImportError:                                 # the setup check runs before the packages are there
            pass
    return _weak


def _ask_macos() -> bool:
    try:
        from Foundation import NSProcessInfo
        p = NSProcessInfo.processInfo()
        if int(p.thermalState()) >= 2:                      # 2 = serious, 3 = critical: the fans are at full speed
            return True
        return bool(p.isLowPowerModeEnabled())
    except Exception:  # noqa: BLE001 - not a Mac, or one too old to say
        return False


def hot() -> bool:
    """macOS says this Mac is hot, or its owner asked it to save power."""
    with _lock:
        if time.time() - _hot["t"] >= HOT_EVERY:
            _hot["t"], _hot["v"] = time.time(), _ask_macos()
        return _hot["v"]


def mode() -> str:
    m = (os.getenv("JARVIS_LIGHT") or settings.get("light", "auto")).strip().lower()
    return m if m in MODES else "auto"


def on() -> bool:
    m = mode()
    return m == "on" or (m == "auto" and (weak() or hot()))


def threads() -> int:
    """How many processor threads one piece of speech work may use."""
    cores = os.cpu_count() or 4
    return max(1, min(2 if on() else 4, cores // 2))
