"""The recent conversation, kept on disk so a restart does not wipe it, and the sense of time.

- save(turns) writes the last KEEP exchanges (what he said, what Jarvis answered, when) to conversation.json.
- load() reads them back at startup.
- time_sense() says the date, the clock time, and how long it has been since the last exchange,
  so Jarvis knows whether this is a new day or a continuation of a talk from a moment ago.
"""
from __future__ import annotations

import datetime as dt
import json
import time

from jarvis import config

FILE = config.DATA_DIR / "conversation.json"
KEEP = 20


def load() -> list[tuple[str, str]]:
    """The saved exchanges as (said, answered). Empty if there is no file or it is unreadable."""
    try:
        d = json.loads(FILE.read_text(encoding="utf-8"))
        return [(str(t["u"]), str(t["a"])) for t in d.get("turns", []) if t.get("u") and t.get("a")][-KEEP:]
    except Exception:
        return []


def last_at() -> float:
    try:
        return float(json.loads(FILE.read_text(encoding="utf-8")).get("last_at", 0.0))
    except Exception:
        return 0.0


def save(turns: list[tuple[str, str]]) -> None:
    try:
        now = time.time()
        body = {"last_at": now, "turns": [{"u": u, "a": a} for u, a in turns[-KEEP:]]}
        config.save_text(FILE, json.dumps(body, ensure_ascii=False, indent=1))
    except Exception as e:  # noqa: BLE001 - a save problem must never break a reply
        print(f"[conversation] could not save: {e!r}")


def _ago(seconds: float) -> str:
    if seconds < 90:
        return "just now"
    if seconds < 3600:
        return f"{int(seconds // 60)} minutes ago"
    if seconds < 86400:
        h = int(seconds // 3600)
        return f"{h} hour{'s' if h != 1 else ''} ago"
    d = int(seconds // 86400)
    return f"{d} day{'s' if d != 1 else ''} ago"


def time_sense(now: dt.datetime | None = None, last: float | None = None) -> str:
    """One line for the prompt: today's date and time, and when the last exchange was."""
    now = now or dt.datetime.now()
    line = f"Right now it is {now.strftime('%A, %d %B %Y, %H:%M')}."
    last = last_at() if last is None else last
    if last:
        last_dt = dt.datetime.fromtimestamp(last)
        if last_dt.date() == now.date():
            line += f" You last spoke with him {_ago(now.timestamp() - last)}, earlier today."
        else:
            line += f" You last spoke with him on {last_dt.strftime('%A, %d %B')}, {_ago(now.timestamp() - last)}."
    else:
        line += " This is the first time you have spoken with him."
    return line
