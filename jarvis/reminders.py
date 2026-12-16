"""Reminders Jarvis speaks itself when they are due.

Each reminder is also put in Apple's Reminders app (so it shows up on the phone too), but Jarvis keeps
its own copy and says it aloud at the time, so the reminder does not depend on Reminders' alert settings.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import time
import uuid

from jarvis import config
from jarvis.core import hub as _hub

FILE = config.DATA_DIR / "reminders.json"
EVERY = 20


def _load() -> list[dict]:
    try:
        d = json.loads(FILE.read_text())
        return d if isinstance(d, list) else []
    except Exception:
        return []


KEEP = 300


def _save(items: list[dict]) -> None:
    # Only reminders already said are trimmed: one still waiting is never dropped, however many spoken ones
    # (a daily reminder adds one each day) came after it.
    config.save_text(FILE, json.dumps(config.trim_finished(items, KEEP, lambda x: x.get("done")), indent=1))


def add(title: str, when: dt.datetime, repeat: str = "") -> dict:
    item = {"id": uuid.uuid4().hex[:8], "title": " ".join(str(title).split()), "at": when.timestamp(), "done": False}
    if repeat in ("day", "week"):
        item["repeat"] = repeat
    _save(_load() + [item])
    return item


def due(now: float | None = None) -> list[dict]:
    now = now or time.time()
    return [x for x in _load() if not x.get("done") and x.get("at", 0) <= now]


def next_time(at: float, repeat: str, now: float | None = None) -> float:
    """The next occurrence of a repeating reminder, always in the future (a Mac asleep for days skips, not floods)."""
    step = 86400 * (7 if repeat == "week" else 1)
    now = now or time.time()
    while at <= now:
        at += step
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


SPOKEN_PREFIXES = ("Sir, a reminder:", "సర్, రిమైండర్:", "सर, रिमाइंडर:")   # how spoken_line starts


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
    if not ready or hub.busy or hub.state != "idle":
        return 0                                           # busy: stays due, and is tried again next round
    for x in ready:
        line = spoken_line(x["title"])
        hub.activity(line, "ask")
        hub.say("jarvis", line)
        hub.emit("announce", text=line)
        await notify_mac(line)                             # visible and audible even if the voice is not heard
        try:
            from . import phone
            if phone.configured():
                await phone.notify(line, title="Reminder")
        except Exception:
            pass
    mark_done([x["id"] for x in ready])
    return len(ready)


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
