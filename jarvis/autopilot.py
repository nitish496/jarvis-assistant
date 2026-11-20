"""Small decisions Jarvis takes without asking: reversible, quiet, and always said aloud afterwards.
Today: mail that clearly needs him (a deadline, a fee, a security alert, university mail) gets a reminder
to deal with it, a few hours later, never in the small hours. Nothing is sent, deleted or paid."""
from __future__ import annotations

import datetime as dt

from jarvis import reminders

FOLLOW_UP_SCORE = 4          # judge() score: university + a keyword, or two urgent words
AFTER_HOURS = 3              # how long after the mail arrives he is reminded
WAKING = (8, 22)             # reminders land between these hours


def when_for(now: dt.datetime) -> dt.datetime:
    t = now + dt.timedelta(hours=AFTER_HOURS)
    if t.hour >= WAKING[1]:
        t = (t + dt.timedelta(days=1)).replace(hour=WAKING[0], minute=30, second=0, microsecond=0)
    elif t.hour < WAKING[0]:
        t = t.replace(hour=WAKING[0], minute=30, second=0, microsecond=0)
    return t


def title_for(row: dict) -> str:
    return f"Deal with mail from {row['sender'][:30]}: {row['subject'][:50]}"


def follow_up(rows: list[dict], now: dt.datetime | None = None) -> list[dict]:
    """Reminders set for the mails that need him. A mail that already has one is skipped. Returns what was set."""
    now = now or dt.datetime.now()
    have = {x["title"] for x in reminders._load() if not x.get("done")}
    made = []
    for r in rows:
        if r.get("score", 0) < FOLLOW_UP_SCORE:
            continue
        title = title_for(r)
        if title in have:
            continue
        made.append(reminders.add(title, when_for(now)))
        have.add(title)
        if len(made) == 2:                      # never flood him
            break
    return made


def line_for(made: list[dict]) -> str:
    if not made:
        return ""
    t = dt.datetime.fromtimestamp(made[0]["at"])
    when = t.strftime("%-I:%M %p").lower()
    return f" I have set a reminder for {when}." if len(made) == 1 else f" I have set {len(made)} reminders, the first for {when}."


QUIET = (23, 7)              # no spoken mail news between 23:00 and 07:00; it waits, and is said after


def quiet_now(now: dt.datetime | None = None) -> bool:
    h = (now or dt.datetime.now()).hour
    return h >= QUIET[0] or h < QUIET[1]
