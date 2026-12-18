"""Local task list (JSON file). Every change emits a "tasks" hub event so the dashboard updates."""
from __future__ import annotations

import asyncio
import json
import re
import threading
import uuid
from datetime import date, datetime, timedelta
from typing import Optional

from jarvis import config
from jarvis.core import hub

_lock = threading.RLock()
_DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
_MONTH_WORDS = {"january": "jan", "february": "feb", "march": "mar", "april": "apr", "june": "jun", "july": "jul",
                "august": "aug", "september": "sep", "sept": "sep", "october": "oct", "november": "nov",
                "december": "dec", **{m: m for m in _MONTHS}}   # real month names only: "5 novels" is not 5 Nov


# ---------------------------------------------------------------- storage
def _load() -> list[dict]:
    try:
        data = json.loads(config.TASKS_FILE.read_text(encoding="utf-8"))
        return [t for t in data if isinstance(t, dict) and "id" in t] if isinstance(data, list) else []
    except Exception:
        return []


def _save(tasks: list[dict]) -> None:
    tmp = config.TASKS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(tasks, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(config.TASKS_FILE)


def _notify() -> None:
    tasks = list_tasks()
    try:
        asyncio.get_running_loop()
        on_loop = True
    except RuntimeError:
        on_loop = False
    try:
        if on_loop or hub.loop is None or hub.loop.is_closed():
            hub.emit("tasks", tasks=tasks)
        else:
            hub.emit_threadsafe("tasks", tasks=tasks)
    except Exception as e:  # a dashboard problem must never lose a task
        print(f"[tasks] could not notify: {e!r}")


# ---------------------------------------------------------------- public API
def list_tasks() -> list[dict]:
    with _lock:
        return _load()


def add_task(title: str, due: Optional[str] = None) -> dict:
    """due may be an ISO date or a phrase like 'tomorrow' / 'friday' / '5 Dec'."""
    title = (title or "").strip()
    if not title:
        raise ValueError("A task needs a title.")
    iso = parse_due(due) if due else None
    task = {"id": uuid.uuid4().hex[:8], "title": title, "done": False, "due": iso,
            "created": datetime.now().isoformat(timespec="seconds")}
    with _lock:
        tasks = _load()
        tasks.append(task)
        _save(tasks)
    _notify()
    return task


def set_done(task_id: str, done: bool = True) -> bool:
    with _lock:
        tasks = _load()
        for t in tasks:
            if t["id"] == task_id:
                t["done"] = bool(done)
                _save(tasks)
                break
        else:
            return False
    _notify()
    return True


def delete_task(task_id: str) -> bool:
    with _lock:
        tasks = _load()
        kept = [t for t in tasks if t["id"] != task_id]
        if len(kept) == len(tasks):
            return False
        _save(kept)
    _notify()
    return True


def find_task(ref: str, open_only: bool = True) -> Optional[dict]:
    """Find by id, exact title, or title substring (case-insensitive)."""
    ref = (ref or "").strip().lower()
    pool = [t for t in list_tasks() if not (open_only and t.get("done"))]
    for t in pool:
        if t["id"].lower() == ref or t["title"].lower() == ref:
            return t
    hits = [t for t in pool if ref and ref in t["title"].lower()]
    return hits[0] if len(hits) == 1 else None      # ambiguous partial match: do not guess


# ---------------------------------------------------------------- due-date parsing
def parse_due(text: Optional[str], today: Optional[date] = None) -> Optional[str]:
    """Best-effort: returns an ISO date string or None."""
    if not text:
        return None
    today = today or date.today()
    s = text.strip().lower()
    # "by friday" / "this friday" said on a Friday: today. A bare "friday" then means next week, as reminders read it.
    same_day = bool(re.match(r"(?:by|due|until|this)\s", s))       # ("before friday" is earlier than Friday)
    s = re.sub(r"^(by|due|on|before|until|for)\s+", "", s)
    same_day = same_day or bool(re.match(r"this\s", s))
    nxt = bool(re.match(r"next\s", s))
    s = re.sub(r"^(this|next|coming)\s+(?=(mon|tue|wed|thu|fri|sat|sun))", "", s)
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        try:
            return date(int(m[1]), int(m[2]), int(m[3])).isoformat()
        except ValueError:
            return None
    if s in ("today", "tonight", "this evening"):
        return today.isoformat()
    if s == "tomorrow":
        return (today + timedelta(days=1)).isoformat()
    if s in ("next week",):
        return (today + timedelta(days=7)).isoformat()
    m = re.fullmatch(r"in (\d+) days?", s)
    if m:
        return (today + timedelta(days=int(m[1]))).isoformat()
    for i, d in enumerate(_DAYS):
        if s == d or s == d[:3]:
            delta = (i - today.weekday()) % 7 or (0 if same_day and not nxt else 7)
            return (today + timedelta(days=delta)).isoformat()
    m = re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)?\s+([a-z]{3,9})", s) or \
        re.fullmatch(r"([a-z]{3,9})\s+(\d{1,2})(?:st|nd|rd|th)?", s)
    if m:
        a, b = m[1], m[2]
        day, word = (int(a), b) if a.isdigit() else (int(b), a)
        mon = _MONTH_WORDS.get(word, "")
        if mon in _MONTHS:
            for year in range(today.year, today.year + 5):      # the next time that day comes (29 Feb: a leap year)
                try:
                    d = date(year, _MONTHS.index(mon) + 1, day)
                except ValueError:
                    continue
                if d >= today:
                    return d.isoformat()
            return None
    return None


_TRAIL = re.compile(
    r"\s*[,]?\s*\b(?:(by|due|on|before|for)\s+)?"
    r"(today|tonight|tomorrow|next week|in \d+ days?|(?:this |next )?(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?"
    r"|\d{1,2}(?:st|nd|rd|th)?\s+[a-z]{3,9}|[a-z]{3,9}\s+\d{1,2}(?:st|nd|rd|th)?)\s*$", re.I)


_SHORT_DAYS = {"mon", "tue", "tues", "wed", "thu", "thur", "thurs", "fri", "sat", "sun"}


def split_due(title: str) -> tuple[str, Optional[str]]:
    """'finish Prolog lab by friday' -> ('finish Prolog lab', '2026-..'). Leaves title alone if no date."""
    m = _TRAIL.search(title)
    if m:
        # only strip when a real date resulted, and the phrase used a marker or is a plain date word. A bare short
        # day name is a word, not a date: "study for the SAT", "read about the sun", "call Mon" keep their title.
        phrase = m.group(2)
        if (not m.group(1) or m.group(1).lower() == "for") and phrase.lower() in _SHORT_DAYS:
            return title.strip(), None              # ("study for sat": the SAT, not Saturday)
        day = re.sub(r"\b(tue)s\b|\b(thu)rs?\b", lambda d: d.group(1) or d.group(2), phrase.lower())
        iso = parse_due(f"{m.group(1).lower()} {day}" if m.group(1) else day)   # "by friday" on a Friday: today
        before = title[:m.start()].strip(" ,")
        if m.group(1) and m.group(1).lower() == "for" and len(before.split()) < 2:
            return title.strip(), None              # "Thanks for today", "Pray for sunday": the title says it
        if iso and before:
            return title[:m.start()].strip(" ,"), iso
    return title.strip(), None


def today_iso() -> str:
    return date.today().isoformat()
