"""Good night: what is waiting tomorrow, gathered in one go, so the last thing he hears is a calm list."""
from __future__ import annotations

import datetime as dt
import time

from jarvis import reminders, tasks
from jarvis.tools.registry import Tool, register


def build(now: dt.datetime | None = None) -> str:
    now = now or dt.datetime.now()
    tomorrow = (now + dt.timedelta(days=1)).date()
    start = dt.datetime.combine(tomorrow, dt.time(0, 0)).timestamp()
    end = start + 86400
    rem = sorted((x for x in reminders._load() if not x.get("done") and start <= x.get("at", 0) < end),
                 key=lambda x: x["at"])
    iso, tom = now.date().isoformat(), tomorrow.isoformat()
    open_t = [t for t in tasks.list_tasks() if not t.get("done")]
    late = [t for t in open_t if t.get("due") and t["due"] < iso]
    due = [t for t in open_t if t.get("due") == tom]
    parts = []
    if rem:
        shown = "; ".join(f"{dt.datetime.fromtimestamp(x['at']):%-I:%M %p} {x['title'][:50]}" for x in rem[:4])
        parts.append(f"Tomorrow's reminders: {shown}.")
    if due:
        parts.append(f"Due tomorrow: {', '.join(t['title'][:40] for t in due[:3])}.")
    if late:
        parts.append(f"{len(late)} overdue task{'s' if len(late) != 1 else ''} still open.")
    return " ".join(parts) or "Tomorrow is clear: no reminders, nothing due."


async def good_night() -> str:
    return build()


register(Tool("good_night", "Say goodnight: lists what is waiting tomorrow (reminders, tasks due, overdue). Use when he says good night or is going to sleep; then wish him a good night in one line.",
              {"type": "object", "properties": {}}, "Info", 0, good_night,
              summary=lambda i: "Checking tomorrow"))


async def focus(minutes: float = 60) -> str:
    from jarvis import autopilot
    m = float(minutes)
    autopilot.focus(m)
    if m <= 0:
        return "Focus is off. I will speak up again."
    return f"Focus on for {round(min(m, 720))} minutes. I will hold mail and battery news, but reminders still ring."


register(Tool("set_focus", "Focus mode: hold spoken mail and battery news for a number of minutes while he studies or works (reminders still ring). Use for focus, do not disturb, studying, working, concentrate. minutes 0 turns it off.",
              {"type": "object", "properties": {"minutes": {"type": "number"}}, "required": ["minutes"]}, "System", 1, focus,
              summary=lambda i: f"Focus for {i.get('minutes', '')} minutes"))


async def repeat_reminder(title: str, time: str, every="day") -> str:
    from jarvis.tools.registry import ToolError
    try:
        h, m = (int(x) for x in time.strip().split(":"))
        assert 0 <= h < 24 and 0 <= m < 60
    except Exception:  # noqa: BLE001
        raise ToolError("I need the time like 07:30.")
    try:
        rule = reminders.repeat_rule(", ".join(map(str, every)) if isinstance(every, (list, tuple)) else every)
    except ValueError:
        raise ToolError("I can repeat a reminder every day, every week, on weekdays, on weekends or on days he names, "
                        "like monday and thursday. Not monthly or every other day.")
    now, days = dt.datetime.now(), reminders.repeat_days(rule)
    at = now.replace(hour=h, minute=m, second=0, microsecond=0)
    while at <= now or (days and at.weekday() not in days):
        at += dt.timedelta(days=1)
    reminders.add(title, at, repeat=rule)
    on = f" on {at:%A}s" if rule == "week" else ""
    return f"I will remind you {reminders.repeat_text(rule)} at {h:02d}:{m:02d}{on}: {title}."


register(Tool("add_repeating_reminder", "A reminder that comes back at a time (HH:MM, 24-hour) every day, every week or on certain weekdays. Spoken by Jarvis.",
              {"type": "object", "properties": {"title": {"type": "string"}, "time": {"type": "string"}, "every": {
                  "type": "string", "description": "day (default), weekdays, weekends, or the days he named: 'monday', "
                  "'monday, wednesday, friday'. 'week' only when he said weekly without a day."}},
               "required": ["title", "time"]}, "Tasks", 1, repeat_reminder,
              summary=lambda i: f"Repeating reminder: {i.get('title', '')}"))


async def snooze(minutes: float = 10) -> str:
    from jarvis.tools.registry import ToolError
    last = reminders.last_spoken()
    if not last:
        raise ToolError("There is no reminder to snooze.")
    m = max(1, min(float(minutes), 24 * 60))
    reminders.add(last["title"], dt.datetime.now() + dt.timedelta(minutes=m))
    return f"Snoozed for {round(m)} minutes: {last['title']}."


register(Tool("snooze_reminder", "Snooze the reminder Jarvis just spoke: it comes back after some minutes (default 10).",
              {"type": "object", "properties": {"minutes": {"type": "number"}}}, "Tasks", 1, snooze,
              summary=lambda i: f"Snoozing {i.get('minutes', 10)} minutes"))


async def pomodoro(work: float = 25, rest: float = 5) -> str:
    """Work for a while with news held, then a short break; both ends are spoken."""
    from jarvis import autopilot
    from jarvis.tools import agent
    w, r = max(1.0, min(float(work), 120.0)), max(1.0, min(float(rest), 60.0))
    autopilot.focus(w)
    await agent.set_timer(w, f"{w:g} minutes done. Take a {r:g} minute break.")
    await agent.set_timer(w + r, "Break is over. Ready for the next round?")
    return f"Pomodoro started: {w:g} minutes of focus, then a {r:g} minute break."


register(Tool("start_pomodoro", "Start a study round: focus mode for the work minutes (default 25), a spoken call when it ends, then a short break (default 5) and a call when it is over.",
              {"type": "object", "properties": {"work": {"type": "number"}, "rest": {"type": "number"}}}, "System", 1, pomodoro,
              summary=lambda i: f"Pomodoro {i.get('work', 25)} minutes"))


async def cancel_reminder(query: str) -> str:
    from jarvis.tools.registry import ToolError
    gone = reminders.cancel(query)
    if not gone:
        raise ToolError("I could not find a waiting reminder with those words.")
    if len(gone) == 1:
        return f"Cancelled: {gone[0]['title']}."
    return f"Cancelled {len(gone)} reminders: " + "; ".join(x["title"][:40] for x in gone[:3]) + "."


register(Tool("cancel_reminder", "Cancel a waiting reminder of Jarvis's own (including ones he set himself for urgent mail or exams). query = a few words from its title.",
              {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}, "Tasks", 1, cancel_reminder,
              summary=lambda i: f"Cancelling reminder {i.get('query', '')}"))


def coming(now: dt.datetime | None = None, days: int = 3) -> str:
    """Jarvis's own waiting reminders and the tasks due in the next few days, soonest first."""
    now = now or dt.datetime.now()
    end = (now + dt.timedelta(days=days)).timestamp()
    rem = sorted((x for x in reminders._load() if not x.get("done") and x.get("at", 0) <= end), key=lambda x: x["at"])
    lim = (now + dt.timedelta(days=days)).date().isoformat()
    due = sorted((t for t in tasks.list_tasks() if not t.get("done") and t.get("due") and t["due"] <= lim), key=lambda t: t["due"])
    parts = []
    if rem:
        parts.append("Reminders: " + "; ".join(f"{dt.datetime.fromtimestamp(x['at']):%a %-I:%M %p} {x['title'][:45]}" for x in rem[:5]) + ".")
    if due:
        parts.append("Tasks due: " + "; ".join(f"{t['due'][5:]} {t['title'][:40]}" for t in due[:5]) + ".")
    return " ".join(parts) or f"Nothing waiting in the next {days} days."


async def whats_coming(days: float = 3) -> str:
    return coming(days=max(1, min(int(days), 30)))


register(Tool("whats_coming", "List what is waiting in the next few days (default 3): Jarvis's own reminders and tasks that are due. Use for 'what is coming up', 'what do I have this week'.",
              {"type": "object", "properties": {"days": {"type": "number"}}}, "Info", 0, whats_coming,
              summary=lambda i: "Checking what is coming"))
