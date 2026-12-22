"""Speech-to-first-word timing: from the moment you stop talking to the first spoken word back.
One line per turn in timings.jsonl, so we can see where the seconds go."""
from __future__ import annotations

import json
import threading
import time

from jarvis import config

FILE = config.DATA_DIR / "timings.jsonl"
STALE = 120.0            # seconds: a first word later than this is no answer to what was heard (a reminder, say)
_t_heard: float | None = None
_marks: dict = {}
_lock = threading.Lock()


def heard() -> None:
    global _t_heard
    with _lock:
        _t_heard = time.time()
        _marks.clear()


def mark(name: str) -> None:
    """Note a step inside this turn (seconds since the user stopped talking). First mark wins."""
    with _lock:
        if _t_heard is not None and name not in _marks:
            _marks[name] = round(time.time() - _t_heard, 2)


def spoken() -> None:
    global _t_heard
    with _lock:
        t0, _t_heard = _t_heard, None
        marks = dict(_marks)
    if t0 is None or time.time() - t0 > STALE:
        return
    row = {"ts": time.time(), "to_first_word_s": round(time.time() - t0, 2), **marks}
    try:
        with open(FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
    except OSError:
        pass


def summary(n: int = 20) -> dict | None:
    """Median and worst of the last n turns, for the diagnostics panel. None until there is data."""
    try:
        rows = [json.loads(x) for x in FILE.read_text(encoding="utf-8").splitlines()[-n:]]
    except (OSError, ValueError):
        return None
    vals = sorted(r["to_first_word_s"] for r in rows if "to_first_word_s" in r)
    if not vals:
        return None
    return {"turns": len(vals), "median_s": vals[len(vals) // 2], "worst_s": vals[-1]}
