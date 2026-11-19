"""Exam dates: Jarvis warns you ahead of time and offers the study summary, on the Mac and on the phone."""
from __future__ import annotations

import datetime as dt

from jarvis import reminders
from jarvis.tools.registry import Tool, ToolError, register, schema

S = {"type": "string"}


def _day(text: str) -> dt.date:
    t = text.strip().lower()
    today = dt.date.today()
    if t in ("today",):
        return today
    if t in ("tomorrow",):
        return today + dt.timedelta(days=1)
    for fmt in ("%Y-%m-%d", "%d %B %Y", "%d %b %Y", "%d %B", "%d %b", "%B %d", "%b %d"):
        try:
            d = dt.datetime.strptime(text.strip(), fmt).date()
            if "%Y" not in fmt:
                d = d.replace(year=today.year)
                if d < today:
                    d = d.replace(year=today.year + 1)
            return d
        except ValueError:
            continue
    raise ToolError("I need the exam date, like 19 November or 2026-11-19.")


async def add_exam(subject: str, date: str) -> str:
    day = _day(date)
    if day < dt.date.today():
        raise ToolError("That date has already passed.")
    made = []
    three = day - dt.timedelta(days=3)
    if three >= dt.date.today():
        when = dt.datetime.combine(three, dt.time(18, 0))
        reminders.add(f"{subject} exam in three days. Shall I draft a study summary, sir?", when)
        made.append(f"{three:%A %d %B} at 18:00")
    morning = dt.datetime.combine(day, dt.time(7, 30))
    if morning > dt.datetime.now():
        reminders.add(f"{subject} exam today. Good luck, sir.", morning)
        made.append(f"the morning of {day:%A %d %B}")
    if not made:
        raise ToolError("That exam is too close for a warning. I can still help you study now.")
    return f"{subject} exam on {day:%A %d %B} is noted. I will remind you on " + " and ".join(made) + "."


register(Tool("add_exam", "Note an exam date: Jarvis reminds him three days before (offering a study summary) and on "
              "the morning of the exam, on the Mac and on his phone. date like '19 November' or '2026-11-19'.",
              schema({"subject": S, "date": S}, ["subject", "date"]), "Tasks", 1, add_exam,
              lambda i: f"Noting exam {i.get('subject', '')}"))
