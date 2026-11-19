"""Is the Mac being used? Read straight from macOS (no subprocess, almost free).

Used to let the microphone sleep when nobody is there: a locked screen, a sleeping display, or no key or
mouse for a while. A fanless MacBook Air stays cooler, and the orange microphone dot goes out.
"""
from __future__ import annotations

try:
    import Quartz
except Exception:  # pragma: no cover - not macOS
    Quartz = None


def idle_seconds() -> float:
    """Seconds since the last key, click or mouse movement."""
    if Quartz is None:
        return 0.0
    try:
        # kCGEventSourceStateCombinedSessionState = 1, kCGAnyInputEventType = ~0
        return float(Quartz.CGEventSourceSecondsSinceLastEventType(1, 0xFFFFFFFF))
    except Exception:
        return 0.0


def screen_locked() -> bool:
    if Quartz is None:
        return False
    try:
        d = Quartz.CGSessionCopyCurrentDictionary() or {}
        return bool(d.get("CGSSessionScreenIsLocked", 0))
    except Exception:
        return False


def display_asleep() -> bool:
    if Quartz is None:
        return False
    try:
        return bool(Quartz.CGDisplayIsAsleep(Quartz.CGMainDisplayID()))
    except Exception:
        return False


def away(idle_limit: float) -> bool:
    """Nobody is at the Mac: locked, display asleep, or idle longer than idle_limit seconds (0 = never by idle)."""
    if screen_locked() or display_asleep():
        return True
    return idle_limit > 0 and idle_seconds() > idle_limit
