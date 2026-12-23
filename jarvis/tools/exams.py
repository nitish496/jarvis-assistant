"""Exam dates: Jarvis warns you ahead of time and offers the study summary, on the Mac and on the phone."""
from __future__ import annotations

import datetime as dt
import re

from jarvis import reminders, tasks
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
        if "%Y" in fmt:
            try:
                return dt.datetime.strptime(text.strip(), fmt).date()
            except ValueError:
                continue
        # No year given: parse it with a year (strptime's default 1900 is no leap year, so "29 February" failed),
        # the next time that day comes round.
        for year in range(today.year, today.year + 5):
            try:
                d = dt.datetime.strptime(f"{text.strip()} {year}", fmt + " %Y").date()
            except ValueError:
                continue
            if d >= today:
                return d
    raise ToolError("I need the exam date, like 19 November or 2026-11-19.")


async def add_exam(subject: str, date: str) -> str:
    day = _day(date)
    if day < dt.date.today():
        raise ToolError("That date has already passed.")
    now = dt.datetime.now()                      # a reminder whose time has gone would go off at once
    made = []
    week = day - dt.timedelta(days=7)
    week_at = dt.datetime.combine(week, dt.time(18, 0))
    if week_at > now:
        reminders.add(f"{subject} exam is a week away. Time to plan your revision, sir.", week_at)
        made.append(f"{week:%A %d %B} at 18:00")
    eve = day - dt.timedelta(days=1)
    eve_at = dt.datetime.combine(eve, dt.time(20, 0))
    if eve_at > now:
        reminders.add(f"{subject} exam is tomorrow. Pack your things and sleep early, sir.", eve_at)
        made.append(f"the evening before at 20:00")
    three = day - dt.timedelta(days=3)
    when = dt.datetime.combine(three, dt.time(18, 0))
    if when > now:
        reminders.add(f"{subject} exam in three days. Shall I draft a study summary, sir?", when)
        made.append(f"{three:%A %d %B} at 18:00")
    morning = dt.datetime.combine(day, dt.time(7, 30))
    if morning > now:
        reminders.add(f"{subject} exam today. Good luck, sir.", morning)
        made.append(f"the morning of {day:%A %d %B}")
    if not made:
        raise ToolError("That exam is too close for a warning. I can still help you study now.")
    return f"{subject} exam on {day:%A %d %B} is noted. I will remind you on " + " and ".join(made) + "."


_NOTED = re.compile(r"(.+) exam today\. Good luck, sir\.")       # the morning reminder add_exam sets


def noted(items: list[dict]) -> list[tuple[str, dt.date]]:
    """The exams he noted with add_exam, read back from their reminders: (subject, day)."""
    return [(m.group(1), dt.date.fromtimestamp(x["at"])) for x in items
            if x.get("at") and not x.get("done") and (m := _NOTED.fullmatch(str(x.get("title", ""))))]


register(Tool("add_exam", "Note an exam date: Jarvis reminds him a week, three days and the evening before (offering a study summary) and on "
              "the morning of the exam, on the Mac and on his phone. date like '19 November' or '2026-11-19'.",
              schema({"subject": S, "date": S}, ["subject", "date"]), "Tasks", 1, add_exam,
              lambda i: f"Noting exam {i.get('subject', '')}"))


def plan_titles(subject: str, topics: list[str], days: int) -> list[str]:
    """One revision task per day: the topics spread over the days, the last day a full run-through."""
    days = max(1, min(days, 7))
    if days == 1:
        return [f"Revise {subject}: everything, then one past paper"]
    topics = [t for t in topics if t] or [f"{subject} part {i + 1}" for i in range(days - 1)]
    out = []
    for i in range(days - 1):
        first = i * len(topics) // (days - 1)           # fewer topics than days: each stays for a few days, in order
        chunk = topics[first:max(first + 1, (i + 1) * len(topics) // (days - 1))]
        out.append(f"Revise {subject}: {', '.join(chunk)}")
    out.append(f"Revise {subject}: past paper and weak spots")
    return out


async def study_plan(subject: str, date: str, topics: str = "") -> str:
    day = _day(date)
    left = (day - dt.date.today()).days
    if left < 1:
        raise ToolError("The exam is too close for a plan. I can help you revise right now.")
    titles = plan_titles(subject, [t.strip() for t in topics.split(",")], left)
    have = {t["title"] for t in tasks.list_tasks() if not t.get("done")}
    start = day - dt.timedelta(days=len(titles))
    made = 0
    for i, title in enumerate(titles):
        if title in have:
            continue
        tasks.add_task(title, (start + dt.timedelta(days=i)).isoformat())
        made += 1
    return f"{made} revision task{'s' if made != 1 else ''} added for {subject}, one a day up to {day:%A %d %B}."


register(Tool("study_plan", "Make a day-by-day revision plan before an exam: one task a day (max 7) with due dates, topics spread over the days, last day a past paper. topics is an optional comma list.",
              schema({"subject": S, "date": S, "topics": S}, ["subject", "date"]), "Tasks", 1, study_plan,
              lambda i: f"Planning revision for {i.get('subject', '')}"))
