"""Ask less over time: after you approve the same risky-but-bounded action several times in a row,
Jarvis stops asking for it. Anything in ALWAYS_ASK, phone actions and anything you have ever denied
still asks every time. Reset: call approvals.forget() (no voice command yet)."""
from __future__ import annotations

import json

from jarvis import config

FILE = config.DATA_DIR / "approvals.json"
AFTER = 5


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
    row = _load().get(tool, {})
    return row.get("yes", 0) >= AFTER and row.get("no", 0) == 0


def forget() -> None:
    _save({})
