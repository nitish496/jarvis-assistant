"""Reminders Jarvis speaks itself when they are due.

Each reminder is also put in Apple's Reminders app (so it shows up on the phone too), but Jarvis keeps
its own copy and says it aloud at the time, so the reminder does not depend on Reminders' alert settings.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import re
import time
import uuid

from jarvis import config, store
from jarvis.core import hub as _hub

FILE = config.DATA_DIR / "reminders.json"
EVERY = 20


def _load() -> list[dict]:
    # one damaged entry must not silence the others, or be said again for ever because it cannot be marked done
    return [x for x in store.load_json(FILE, list, "reminders")
            if isinstance(x, dict) and "id" in x and "title" in x and isinstance(x.get("at"), (int, float))]


KEEP = 300


def _save(items: list[dict]) -> None:
    # Only reminders already said are trimmed: one still waiting is never dropped, however many spoken ones
    # (a daily reminder adds one each day) came after it.
    config.save_text(FILE, json.dumps(config.trim_finished(items, KEEP, lambda x: x.get("done")), indent=1))


_DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_DAY_WORD = re.compile(r"(mon|tue|wed|thu|fri|sat|sun)(?:day|sday|nesday|rsday|urday|r|rs|s)?s?")
_FILLER = {"every", "each", "single", "on", "and", "the", "all", "of", "in", "at", "morning", "mornings", "afternoon",
           "afternoons", "evening", "evenings", "night", "nights"}


def repeat_rule(text: str) -> str:
    """How often, as it is saved: "day", "week" (the same weekday as the first time) or the days it comes on
    ("mon", "mon,wed,fri"). Raises ValueError for anything else ("month", "every other day"): never a guess."""
    low = re.sub(r"\b(week) ?(day|end)", r"\1\2", str(text).lower())
    low = re.sub(r"\s*(?:-|–|\bto\b|\bthrough\b|\btill\b|\buntil\b)\s*", " to ", low)
    words = [w for w in re.findall(r"[^\s,;&+/.]+", low) if w not in _FILLER]
    if not words or words in (["day"], ["days"], ["daily"], ["everyday"]):
        return "day"
    if words in (["week"], ["weekly"]):
        return "week"
    if words[0] in ("week", "weekly"):                       # "every week on monday"
        words = words[1:]
    days: set[int] = set()
    span = False
    last = None
    for w in words:
        m = _DAY_WORD.fullmatch(w)
        if m:
            n = _DAYS.index(m.group(1))
            days |= {(last + i) % 7 for i in range((n - last) % 7 + 1)} if span else {n}     # "monday to friday"
            span, last = False, n
        elif w == "to" and last is not None and not span:
            span = True
        elif w in ("weekday", "weekdays") and not span:
            days |= {0, 1, 2, 3, 4}
            last = None
        elif w in ("weekend", "weekends") and not span:
            days |= {5, 6}
            last = None
        else:
            raise ValueError(f"cannot repeat {text!r}")
    if span:
        raise ValueError(f"cannot repeat {text!r}")
    return "day" if len(days) == 7 else ",".join(_DAYS[n] for n in sorted(days))


def repeat_days(rule: str) -> set[int]:
    """The weekdays (Monday 0) a saved rule names; empty for "day" and "week"."""
    return {_DAYS.index(d) for d in str(rule).split(",") if d in _DAYS}


def repeat_text(rule: str) -> str:
    """A saved rule in words: "every day", "every weekday", "every Monday and Thursday"."""
    days = sorted(repeat_days(rule))
    if not days:
        return "every week" if rule == "week" else "every day"
    if days == [0, 1, 2, 3, 4]:
        return "every weekday"
    names = [DAY_NAMES[n] for n in days]
    return "every " + (", ".join(names[:-1]) + " and " if names[1:] else "") + names[-1]


def add(title: str, when: dt.datetime, repeat: str = "") -> dict:
    item = {"id": uuid.uuid4().hex[:8], "title": " ".join(str(title).split()), "at": when.timestamp(), "done": False}
    if repeat:
        item["repeat"] = repeat_rule(repeat)
    _save(_load() + [item])
    return item


def due(now: float | None = None) -> list[dict]:
    now = now or time.time()
    return [x for x in _load() if not x.get("done") and x.get("at", 0) <= now]


def next_time(at: float, repeat: str, now: float | None = None) -> float:
    """The next occurrence of a repeating reminder, always in the future (a Mac asleep for days skips, not floods)."""
    now = now or time.time()
    days = repeat_days(repeat)
    step = dt.timedelta(days=7 if repeat == "week" else 1)
    when = first = dt.datetime.fromtimestamp(at)      # by the clock on the wall: 07:30 stays 07:30 when it changes
    while at <= now or (days and when.weekday() not in days):
        when += step
        at += round(when.timestamp() - first.timestamp())
        first = when
    return at


def mark_done(ids: list[str]) -> None:
    items = _load()
    again = []
    for x in items:
        if x["id"] in ids and not x.get("done"):
            x["done"] = True
            x["spoken"] = time.time()
            if x.get("repeat"):
                again.append({"id": uuid.uuid4().hex[:8], "title": x["title"], "done": False, "repeat": x["repeat"],
                              "at": next_time(x.get("at", 0), x["repeat"])})
        elif x["id"] in ids:
            x["done"] = True
    _save(items + again)


def cancel(query: str) -> list[dict]:
    """Remove waiting reminders whose title mentions the words in `query` (all words must appear). Returns what was removed.
    An empty query cancels nothing: it must say which one."""
    words = [w for w in query.lower().split() if len(w) > 1]
    if not words:
        return []
    items = _load()
    gone = [x for x in items if not x.get("done") and all(w in x["title"].lower() for w in words)]
    if gone:
        ids = {x["id"] for x in gone}
        _save([x for x in items if x["id"] not in ids])
    return gone


def last_spoken() -> dict | None:
    done = [x for x in _load() if x.get("done") and x.get("spoken")]
    return max(done, key=lambda x: x["spoken"]) if done else None


def pending_text() -> str:
    left = [x for x in _load() if not x.get("done")]
    if not left:
        return "No reminders waiting."
    return "\n".join(f"{dt.datetime.fromtimestamp(x['at']):%A %d %B at %H:%M}: {x['title']}" for x in sorted(left, key=lambda x: x["at"]))


def spoken_line(title: str) -> str:
    """The reminder as Jarvis says it, in the script the reminder was written in."""
    title = title.strip()
    end = "" if title.endswith((".", "!", "?", "।")) else None      # "... sir?" is not read as "sir?."
    if any("\u0c00" <= c <= "\u0c7f" for c in title):
        return f"సర్, రిమైండర్: {title}{'.' if end is None else end}"
    if any("\u0900" <= c <= "\u097f" for c in title):
        return f"सर, रिमाइंडर: {title}{'।' if end is None else end}"
    return f"Sir, a reminder: {title}{'.' if end is None else end}"


async def notify_mac(line: str) -> bool:
    """A macOS notification with a sound. It shows even if the speech never reaches the user (wrong output
    device, speech engine down, Jarvis busy), so a reminder is never only inside the chat window."""
    import asyncio as _a
    safe = " ".join(line.split()).replace("\\", "").replace('"', "'")[:200]
    try:
        proc = await _a.create_subprocess_exec(
            "osascript", "-e",
            f'display notification "{safe}" with title "Jarvis reminder" sound name "Glass"',
            stdout=_a.subprocess.DEVNULL, stderr=_a.subprocess.DEVNULL)
        return (await _a.wait_for(proc.wait(), 8)) == 0
    except Exception:
        return False


async def fire_due(hub) -> int:
    """Deliver every reminder that is due now (once each). Returns how many were delivered."""
    ready = due()
    from jarvis import autopilot
    if not ready or not autopilot.may_speak(hub):
        return 0                                           # busy: stays due, and is tried again next round
    said = 0
    for x in ready:
        if said and getattr(hub, "user_speaking", False):
            break                                          # he began to talk after the first: the rest wait their turn
        said += 1
        line = spoken_line(x["title"])
        hub.activity(line, "ask")
        hub.say("jarvis", line)
        hub.emit("announce", text=line)
        mark_done([x["id"]])                               # said: "snooze" right now means this one, not an older one
        await notify_mac(line)                             # visible and audible even if the voice is not heard
        try:
            from . import phone
            if phone.configured():
                await phone.notify(line, title="Reminder")
        except Exception:
            pass
    return said


async def run(hub=None) -> None:
    """Background: speak each reminder when its time comes, once."""
    hub = hub or _hub
    await asyncio.sleep(20)
    while True:
        try:
            await fire_due(hub)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            print(f"[reminders] {e!r}")
        await asyncio.sleep(EVERY)


def next_pending() -> dict | None:
    """The next reminder still waiting, for the notch's glance line: {"title", "minutes"} or None."""
    left = [x for x in _load() if not x.get("done")]
    if not left:
        return None
    x = min(left, key=lambda x: x.get("at", 0))
    return {"title": x["title"], "minutes": max(0, round((x.get("at", 0) - time.time()) / 60))}
