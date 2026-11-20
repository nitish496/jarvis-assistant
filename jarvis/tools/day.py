"""Plan my day: the three things that matter most today, picked from tasks and reminders, so the day starts with a short list."""
from __future__ import annotations

import datetime as dt

from jarvis import reminders, tasks
from jarvis.tools.registry import Tool, register


def pick(now: dt.datetime | None = None, limit: int = 3) -> list[str]:
    """Overdue first (oldest due first), then due today, then undated tasks; a reminder later today is added as a time marker."""
    now = now or dt.datetime.now()
    iso = now.date().isoformat()
    open_t = [t for t in tasks.list_tasks() if not t.get("done")]
    overdue = sorted((t for t in open_t if t.get("due") and t["due"] < iso), key=lambda t: t["due"])
    today = [t for t in open_t if t.get("due") == iso]
    loose = [t for t in open_t if not t.get("due")]
    out = [f"{t['title']} (overdue)" for t in overdue] + [t["title"] for t in today] + [t["title"] for t in loose]
    out = out[:limit]
    end = dt.datetime.combine(now.date(), dt.time(23, 59)).timestamp()
    later = sorted((x for x in reminders._load() if not x.get("done") and now.timestamp() < x.get("at", 0) <= end),
                   key=lambda x: x["at"])
    if later:
        x = later[0]
        out.append(f"at {dt.datetime.fromtimestamp(x['at']):%-I:%M %p}: {x['title']}")
    return out


async def plan_my_day() -> str:
    items = pick()
    if not items:
        return "Your day is clear: no tasks and nothing waiting today."
    return "Today's focus: " + "; ".join(f"{i}. {t}" for i, t in enumerate(items, 1)) + "."


register(Tool("plan_my_day", "Pick the few things that matter most today from his tasks and reminders (overdue first). Use for 'plan my day', 'what should I do today'.",
              {"type": "object", "properties": {}}, "Info", 0, plan_my_day, summary=lambda i: "Planning the day"))
