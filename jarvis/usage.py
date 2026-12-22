"""What Claude costs: tokens used per model, by day and by month, and an optional monthly budget.

People who buy Jarvis use their own Anthropic key, so they pay per token. This keeps a running total on this Mac
(nothing is sent anywhere), answers "how much have I spent this month?", warns once at 80% of the budget set in
JARVIS_MONTHLY_BUDGET (US dollars), and from 100% sends every request to the small, cheap model (FAST_MODEL) until
the month ends or the budget is raised. Prices are Anthropic's list prices per million tokens; a model not in the
table is counted in tokens but given no price.
"""
from __future__ import annotations

import json
import re
import os
import threading
import time

from jarvis import config

FILE = config.DATA_DIR / "usage.json"
KEEP_DAYS = 62
WARN_AT = 0.8

# US dollars per million tokens: input, output, cache read. Cache writes (5-minute) cost 1.25x input.
PRICES = {
    "claude-fable-5-2": (8.0, 40.0, 0.20),
    "claude-mythos-5-2": (8.0, 40.0, 0.20),
    "claude-fable-5-1": (10.0, 50.0, 0.25),
    "claude-mythos-5-1": (10.0, 50.0, 0.25),
    "claude-fable-5": (10.0, 50.0, 1.0),
    "claude-opus-5-6": (4.0, 20.0, 0.20),
    "claude-opus-5-5": (4.0, 20.0, 0.20),
    "claude-opus-5": (5.0, 25.0, 0.50),
    "claude-opus-4-8": (5.0, 25.0, 0.50),
    "claude-opus-4-7": (5.0, 25.0, 0.50),
    "claude-opus-4-6": (5.0, 25.0, 0.50),
    "claude-opus-4-5": (5.0, 25.0, 0.50),
    "claude-sonnet-5-6": (2.0, 10.0, 0.10),
    "claude-sonnet-5-5": (2.0, 10.0, 0.10),
    "claude-sonnet-5": (2.0, 10.0, 0.20),
    "claude-sonnet-4-6": (3.0, 15.0, 0.30),
    "claude-sonnet-4-5": (3.0, 15.0, 0.30),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
    "claude-haiku-4-5": (1.0, 5.0, 0.10),
}
_lock = threading.Lock()
_warned: dict = {"month": "", "level": 0}


def _price(model: str) -> tuple[float, float, float] | None:
    from jarvis.brain import _model_id
    m = _model_id(model)
    for name in sorted(PRICES, key=len, reverse=True):        # "claude-opus-5-5" before "claude-opus-5"
        if m == name or m.startswith(name + "-"):              # dated ids: claude-haiku-4-5-20251001
            return PRICES[name]
    return None


def budget() -> float:
    try:
        return max(0.0, float(os.getenv("JARVIS_MONTHLY_BUDGET", "0") or 0))
    except ValueError:
        return 0.0


def _load() -> dict:
    try:
        d = json.loads(FILE.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def cost(model: str, t: dict) -> float | None:
    p = _price(model)
    if p is None:
        return None
    pin, pout, pread = p
    return (t.get("in", 0) * pin + t.get("out", 0) * pout + t.get("cache_read", 0) * pread
            + t.get("cache_write", 0) * pin * 1.25) / 1_000_000


def record(model: str, usage, now: float | None = None) -> None:
    """Add one response's usage (the API's usage object or a dict) to today's and this month's totals."""
    if usage is None or not model:
        return
    g = (lambda k: getattr(usage, k, None) or 0) if not isinstance(usage, dict) else (lambda k: usage.get(k) or 0)
    add = {"in": int(g("input_tokens")), "out": int(g("output_tokens")),
           "cache_read": int(g("cache_read_input_tokens")), "cache_write": int(g("cache_creation_input_tokens"))}
    if not any(add.values()):
        return
    day = time.strftime("%Y-%m-%d", time.localtime(now or time.time()))
    with _lock:
        d = _load()
        days = d.setdefault("days", {})
        per = days.setdefault(day, {}).setdefault(model, {})
        for k, v in add.items():
            per[k] = per.get(k, 0) + v
        for old in sorted(days)[:-KEEP_DAYS]:                 # two months of days is enough for any month total
            del days[old]
        try:
            config.save_text(FILE, json.dumps(d, indent=1))
        except OSError as e:
            print(f"[usage] could not save: {e!r}")
    _check_budget(now)


def _sum(days: dict, prefix: str) -> tuple[float, dict, bool]:
    """Dollars spent on days starting with prefix, per model, and whether some model had no known price."""
    total, by, unknown = 0.0, {}, False
    for day, models in days.items():
        if not day.startswith(prefix):
            continue
        for model, t in models.items():
            c = cost(model, t)
            if c is None:
                unknown = True
                continue
            total += c
            by[model] = by.get(model, 0.0) + c
    return total, by, unknown


def spent(period: str = "month", now: float | None = None) -> float:
    t = time.localtime(now or time.time())
    prefix = time.strftime("%Y-%m-%d" if period == "day" else "%Y-%m", t)
    return _sum(_load().get("days", {}), prefix)[0]


def over_budget(now: float | None = None) -> bool:
    b = budget()
    return b > 0 and spent("month", now) >= b


def _check_budget(now: float | None = None) -> None:
    b = budget()
    if b <= 0:
        return
    month = time.strftime("%Y-%m", time.localtime(now or time.time()))
    if _warned["month"] != month or _warned.get("budget") != b:
        # A warning already given this month is kept in usage.json, so a restart does not give it again;
        # a new month or a changed budget starts over.
        w = _load().get("warned") or {}
        same = isinstance(w, dict) and w.get("month") == month and w.get("budget") == b
        _warned.update(month=month, budget=b, level=int(w.get("level", 0) or 0) if same else 0)
    s = spent("month", now)
    level = 2 if s >= b else 1 if s >= WARN_AT * b else 0
    if level <= _warned["level"]:
        return
    _warned["level"] = level
    with _lock:
        d = _load()
        d["warned"] = {"month": month, "budget": b, "level": level}
        try:
            config.save_text(FILE, json.dumps(d, indent=1))
        except OSError as e:
            print(f"[usage] could not save: {e!r}")
    if level == 2:
        line = (f"Sir, this month's Claude spending has reached your budget of ${b:.2f}. Until next month I will "
                "answer with the smaller, cheaper model. Raise JARVIS_MONTHLY_BUDGET to change that.")
    else:
        line = f"Sir, this month's Claude spending is ${s:.2f}, past 80% of your ${b:.2f} budget."
    try:
        from jarvis.core import hub
        hub.activity(line, "warn")
        hub.say("jarvis", line)
    except Exception:
        pass


def _short(model: str) -> str:
    from jarvis.brain import _model_id
    m = re.sub(r"-\d{8}$", "", _model_id(model).removeprefix("claude-"))      # drop a date: haiku-4-5-20251001
    m = re.sub(r"-(\d+)-(\d{1,2})$", r"-\1.\2", m)                         # sonnet-4-6 -> sonnet-4.6
    m = re.sub(r"^(\d+)-(\d{1,2})-", r"\1.\2-", m)                         # older names: 3-5-sonnet -> 3.5-sonnet
    return m.replace("-", " ").title()


def report(now: float | None = None) -> str:
    days = _load().get("days", {})
    t = time.localtime(now or time.time())
    month, by, unknown = _sum(days, time.strftime("%Y-%m", t))
    today = _sum(days, time.strftime("%Y-%m-%d", t))[0]
    if not by and not unknown:
        return "No Claude use recorded this month yet."
    parts = ", ".join(f"{_short(m)} ${c:.2f}" for m, c in sorted(by.items(), key=lambda x: -x[1]))
    out = f"This month: ${month:.2f}" + (f" ({parts})" if len(by) > 1 else "") + f". Today: ${today:.2f}."
    b = budget()
    if b:
        out += f" Budget ${b:.2f} a month, {min(100, round(100 * month / b))}% used."
        if month >= b:
            out += " Over budget: using the smaller model until next month."
    if unknown:
        out += " (Some use was on a model I have no price for, so the real total is a little higher.)"
    return out + " These are estimates from list prices; your Anthropic console has the exact bill."


def summary(now: float | None = None) -> dict:
    """For the dashboard."""
    return {"month_usd": round(spent("month", now), 4), "today_usd": round(spent("day", now), 4),
            "budget_usd": budget(), "over_budget": over_budget(now)}
