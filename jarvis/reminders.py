"""Reminders Jarvis speaks itself when they are due.

Each reminder is also put in Apple's Reminders app (so it shows up on the phone too), but Jarvis keeps
its own copy and says it aloud at the time, so the reminder does not depend on Reminders' alert settings.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import time
import uuid
from pathlib import Path

from jarvis import config
from jarvis.core import hub as _hub

FILE = Path(os.path.expanduser("~/Library/Application Support/Jarvis")) / "reminders.json"
EVERY = 20


def _load() -> list[dict]:
    try:
        d = json.loads(FILE.read_text())
        return d if isinstance(d, list) else []
    except Exception:
        return []


def _save(items: list[dict]) -> None:
    config.save_text(FILE, json.dumps(items[-300:], indent=1))


def add(title: str, when: dt.datetime) -> dict:
    item = {"id": uuid.uuid4().hex[:8], "title": " ".join(str(title).split()), "at": when.timestamp(), "done": False}
    _save(_load() + [item])
    return item


def due(now: float | None = None) -> list[dict]:
    now = now or time.time()
    return [x for x in _load() if not x.get("done") and x.get("at", 0) <= now]


def mark_done(ids: list[str]) -> None:
    items = _load()
    for x in items:
        if x["id"] in ids:
            x["done"] = True
    _save(items)


def pending_text() -> str:
    left = [x for x in _load() if not x.get("done")]
    if not left:
        return "No reminders waiting."
    return "\n".join(f"{dt.datetime.fromtimestamp(x['at']):%A %d %B at %H:%M}: {x['title']}" for x in sorted(left, key=lambda x: x["at"]))


async def run(hub=None) -> None:
    """Background: speak each reminder when its time comes, once."""
    hub = hub or _hub
    await asyncio.sleep(20)
    while True:
        try:
            ready = due()
            if ready and not (hub.busy or hub.state != "idle"):
                for x in ready:
                    line = f"Sir, a reminder: {x['title']}."
                    hub.activity(line, "ask")
                    hub.say("jarvis", line)
                    hub.emit("announce", text=line)
                    try:
                        from . import phone
                        if phone.configured():
                            await phone.notify(line, title="Reminder")
                    except Exception:
                        pass
                mark_done([x["id"] for x in ready])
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
