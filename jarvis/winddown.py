"""Wind-down: once an evening, between 22:30 and 23:00, one calm line if something is waiting tomorrow.
Said once a day, never during focus mode, never while he is mid-request. Changes nothing."""
from __future__ import annotations

import asyncio
import datetime as dt

from jarvis import reminders, settings, tasks

WINDOW = (dt.time(22, 30), dt.time(23, 0))


def tomorrow_items(now: dt.datetime) -> tuple[int, str]:
    """(how many things are due tomorrow, the time of the first reminder as '9:00 AM' or '')."""
    tom = (now + dt.timedelta(days=1)).date()
    start = dt.datetime.combine(tom, dt.time(0, 0)).timestamp()
    rem = sorted(x["at"] for x in reminders._load() if not x.get("done") and start <= x.get("at", 0) < start + 86400)
    due = [t for t in tasks.list_tasks() if not t.get("done") and t.get("due") == tom.isoformat()]
    first = f"{dt.datetime.fromtimestamp(rem[0]):%-I:%M %p}" if rem else ""
    return len(rem) + len(due), first


def line(now: dt.datetime | None = None, shown_day: str = "") -> str | None:
    """The wind-down line, or None (outside the window, already said today, or nothing tomorrow)."""
    now = now or dt.datetime.now()
    if not (WINDOW[0] <= now.time() < WINDOW[1]) or shown_day == now.date().isoformat():
        return None
    n, first = tomorrow_items(now)
    if not n:
        return None
    start = f", the first at {first}" if first else ""
    return f"Sir, {n} thing{'s' if n != 1 else ''} waiting tomorrow{start}. Say good night and I will list them."


async def run(hub, speak, every: float = 300.0) -> None:
    from jarvis import autopilot
    await asyncio.sleep(60)
    while True:
        try:
            text = None if (hub.busy or hub.state != "idle" or autopilot.focusing()) else \
                line(shown_day=settings.get("winddown_day", ""))
            if text:
                settings.put("winddown_day", dt.date.today().isoformat())
                hub.activity(text, "info")
                speak(text)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            print(f"[winddown] error: {e!r}")
        await asyncio.sleep(every)
