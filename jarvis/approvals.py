"""Ask less over time: after you approve the same risky-but-bounded action several times in a row,
Jarvis stops asking for it. Anything in ALWAYS_ASK, phone actions and anything you have ever denied
still asks every time. Reset: call approvals.forget() (no voice command yet)."""
from __future__ import annotations

import json

from jarvis import config

FILE = config.DATA_DIR / "approvals.json"
AFTER = 5
# Never learned: a standing job works by itself on a schedule from then on, so making or removing one is
# asked every time (as standing.py promises). The keyboard and click tools ask only when the action sends, pays,
# deletes or runs a command, so five yeses to a "Submit" say nothing about a later "Pay now".
NEVER = {"add_standing_job", "remove_standing_job", "press_keys", "type_text", "type_into_box", "click_on_screen",
         "click_menu", "browser_click", "browser_type"}


def _load() -> dict:
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(d: dict) -> None:
    try:
        FILE.write_text(json.dumps(d), encoding="utf-8")
    except OSError:
        pass


def record(tool: str, allowed: bool) -> None:
    d = _load()
    row = d.setdefault(tool, {"yes": 0, "no": 0})
    row["yes" if allowed else "no"] += 1
    _save(d)


def can_skip(tool: str) -> bool:
    if tool in NEVER:
        return False
    row = _load().get(tool, {})
    return row.get("yes", 0) >= AFTER and row.get("no", 0) == 0


def forget() -> None:
    _save({})
