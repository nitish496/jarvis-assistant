"""Habit hooks: once in a while, Jarvis offers one feature you haven't used lately.

Used = a successful tool run in the action log. The offer shows as one short line on the
morning card, and never the same feature twice within two weeks."""
from __future__ import annotations

import json
import time

from jarvis import config

WEEK = 7 * 86400
TIP_GAP = 14 * 86400
STATE = config.DATA_DIR / "habits.json"

# (tool name, one example to say)
FEATURES = [
    ("add_reminder", "remind me at six to call home"),
    ("check_mail", "check my mail"),
    ("set_away", "turn on away mode"),
    ("add_exam", "my physics exam is on the twelfth"),
    ("recall", "what did I say about my project"),
    ("save_recipe", "learn this routine as morning mode"),
    ("phone_notify", "ping my phone when the build is done"),
    ("news", "what's the news today"),
    ("set_voice", "use the Charon voice"),
    ("set_colour", "make the glow green"),
    ("plan_my_day", "plan my day"),
    ("start_pomodoro", "start a pomodoro"),
    ("good_night", "good night"),
    ("add_repeating_reminder", "remind me every day at 7:30 to take vitamins"),
    ("study_plan", "make a study plan for physics, exam on the 20th"),
]


def _his(e: dict) -> bool:
    """A successful action he asked for: a background job's own steps say nothing about what he uses."""
    return e.get("outcome") == "ok" and not e.get("job")


def last_used(now: float | None = None) -> dict[str, float]:
    """Latest successful run per tool, from the action log."""
    seen: dict[str, float] = {}
    try:
        with open(config.ACTION_LOG, encoding="utf-8") as f:
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if _his(e):
                    seen[e["tool"]] = max(seen.get(e["tool"], 0.0), float(e.get("ts", 0)))
    except OSError:
        pass
    return seen


def _state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def pick(registry_names: set[str], now: float | None = None) -> tuple[str, str] | None:
    """(tool, tip line) for today's card, or None. Only features that exist and are unused for a week."""
    now = now or time.time()
    used = last_used(now)
    shown = _state().get("shown", {})
    for tool, example in FEATURES:
        if tool not in registry_names:
            continue
        if now - used.get(tool, 0.0) < WEEK:
            continue
        if now - shown.get(tool, 0.0) < TIP_GAP:
            continue
        return tool, f'Try: say "{example}".'
    return None


def mark_shown(tool: str, now: float | None = None) -> None:
    now = now or time.time()
    st = _state()
    st.setdefault("shown", {})[tool] = now
    try:
        STATE.write_text(json.dumps(st), encoding="utf-8")
    except OSError:
        pass


def streak(now: float | None = None) -> int:
    """Days in a row (ending today or yesterday) with at least one successful action. 0 if none."""
    from datetime import datetime, timedelta
    now = now or time.time()
    days = set()
    try:
        with open(config.ACTION_LOG, encoding="utf-8") as f:
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if _his(e) and e.get("ts"):
                    days.add(datetime.fromtimestamp(float(e["ts"])).date())
    except OSError:
        return 0
    d = datetime.fromtimestamp(now).date()
    if d not in days:
        d -= timedelta(days=1)
    n = 0
    while d in days:
        n += 1
        d -= timedelta(days=1)
    return n


def streak_line(now: float | None = None) -> str | None:
    """A short line once the streak reaches 3 days; None otherwise."""
    n = streak(now)
    return f"{n} days in a row working together." if n >= 3 else None


def week_counts(now: float | None = None, days: int = 7) -> dict[str, int]:
    """Successful runs per tool over the last `days` days, from the action log."""
    now = now or time.time()
    out: dict[str, int] = {}
    try:
        with open(config.ACTION_LOG, encoding="utf-8") as f:
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if _his(e) and now - float(e.get("ts", 0)) <= days * 86400:
                    out[e["tool"]] = out.get(e["tool"], 0) + 1
    except OSError:
        pass
    return out


def week_recap(now: float | None = None) -> str:
    c = week_counts(now)
    if not c:
        return "Nothing logged this week yet."
    total = sum(c.values())
    top = sorted(c.items(), key=lambda kv: -kv[1])[:3]
    names = ", ".join(f"{t.replace('_', ' ')} {n} times" for t, n in top)
    return f"This week I did {total} things for you. Most used: {names}."


def monday_recap(today=None, now: float | None = None) -> str | None:
    """On a Monday, last week in one line for the morning card; None on other days or with nothing logged."""
    import datetime as dt
    today = today or dt.date.today()
    if today.weekday() != 0:
        return None
    text = week_recap(now)
    return None if text.startswith("Nothing") else text.replace("This week I did", "I did", 1)
