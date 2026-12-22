"""Routine learning: spot a short sequence of actions you repeat across different days, and offer
once to save it as a recipe. Saving still needs your yes (the save_recipe tool asks in its own words).

A session = actions less than 10 minutes apart. A routine = the same 2-3 tool names in order,
seen in at least 3 different sessions over 14 days. Tools that ask first are never suggested."""
from __future__ import annotations

import json
import time
from collections import Counter

from jarvis import config
from jarvis.tools.registry import ALWAYS_ASK

GAP = 600
WINDOW = 14 * 86400
MIN_SESSIONS = 3
OFFER_EVERY = 30 * 86400
STATE = config.DATA_DIR / "routines.json"


def _sessions(now: float) -> list[list[str]]:
    rows = []
    try:
        with open(config.ACTION_LOG, encoding="utf-8") as f:
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if e.get("job"):
                    continue                        # a background job repeating its steps is not his routine
                if e.get("outcome") == "ok" and now - e.get("ts", 0) < WINDOW and e.get("tool") not in ALWAYS_ASK:
                    rows.append((float(e["ts"]), e["tool"]))
    except OSError:
        return []
    rows.sort()
    out, cur, last = [], [], None
    for ts, tool in rows:
        if last is not None and ts - last > GAP and cur:
            out.append(cur)
            cur = []
        if not cur or cur[-1] != tool:
            cur.append(tool)
        last = ts
    if cur:
        out.append(cur)
    return out


def candidates(now: float | None = None) -> list[tuple[str, ...]]:
    """Sequences seen in enough separate sessions, most common first."""
    now = now or time.time()
    seen: Counter = Counter()
    for sess in _sessions(now):
        grams = set()
        for n in (2, 3):
            for i in range(len(sess) - n + 1):
                g = tuple(sess[i:i + n])
                if len(set(g)) == len(g):           # no repeats inside one routine
                    grams.add(g)
        seen.update(grams)
    return [g for g, c in seen.most_common() if c >= MIN_SESSIONS]


def _state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def offer(registry_names: set[str], now: float | None = None) -> tuple[str, ...] | None:
    """One routine worth offering today, or None. Each one is offered at most once a month."""
    now = now or time.time()
    offered = _state().get("offered", {})
    for g in candidates(now):
        if not set(g) <= registry_names:
            continue
        if now - offered.get(" > ".join(g), 0.0) < OFFER_EVERY:
            continue
        return g
    return None


def mark_offered(steps: tuple[str, ...], now: float | None = None) -> None:
    st = _state()
    st.setdefault("offered", {})[" > ".join(steps)] = now or time.time()
    st["last"] = " > ".join(steps)
    try:
        STATE.write_text(json.dumps(st), encoding="utf-8")
    except OSError:
        pass


def line(steps: tuple[str, ...]) -> str:
    return f"You often do {', then '.join(s.replace('_', ' ') for s in steps)}. Say 'save that as a routine' and I will remember it."


def last_offered() -> tuple[str, ...] | None:
    """The routine that was offered most recently, so 'save that as a routine' knows what 'that' is."""
    st = _state()
    key = st.get("last")
    return tuple(key.split(" > ")) if key else None

