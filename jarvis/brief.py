"""Morning brief: built locally from the task list, no model call, works offline."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Optional

from jarvis import tasks

MAX_WORDS = 35


def _short(title: str, n: int = 6) -> str:
    w = title.split()
    return " ".join(w[:n])


def _bucket(label: str, items: list[dict], verb_one: str, verb_many: str) -> Optional[str]:
    if not items:
        return None
    if len(items) <= 2:
        names = " and ".join(_short(t["title"]) for t in items)
        return f"{names} {verb_one if len(items) == 1 else verb_many} {label}."
    return f"{len(items)} tasks are {label}."


def build_brief(today: Optional[date] = None) -> str:
    today = today or date.today()
    open_tasks = [t for t in tasks.list_tasks() if not t.get("done")]
    if not open_tasks:
        return f"{_greeting()} Your task list is empty."
    n = len(open_tasks)
    parts = [_greeting(), f"You have {n} task{'s' if n != 1 else ''}."]
    iso = today.isoformat()
    tomorrow = (today + timedelta(days=1)).isoformat()
    overdue = [t for t in open_tasks if t.get("due") and t["due"] < iso]
    due_today = [t for t in open_tasks if t.get("due") == iso]
    due_tom = [t for t in open_tasks if t.get("due") == tomorrow]
    for s in (_bucket("overdue", overdue, "is", "are"),
              _bucket("due today", due_today, "is", "are"),
              _bucket("due tomorrow", due_tom, "is", "are")):
        if s:
            parts.append(s)
    while len(" ".join(parts).split()) > MAX_WORDS and len(parts) > 2:
        parts.pop()
    return " ".join(parts)


async def morning_brief() -> str:
    return build_brief()


def _greeting() -> str:
    """Time-of-day greeting, in the butler's voice when the persona is on."""
    from datetime import datetime

    from . import config
    h = datetime.now().hour
    word = "Good morning" if h < 12 else "Good afternoon" if h < 17 else "Good evening"
    return f"{word}, sir." if config.PERSONA_SIR else f"{word}."
