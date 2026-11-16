"""Lasting facts Jarvis has learned about the user. A small JSON list on this Mac only."""
from __future__ import annotations

import json

from jarvis import config

MAX_FACTS = 60


def facts() -> list[str]:
    try:
        d = json.loads(config.MEMORY_FILE.read_text())
        return [str(f) for f in d if str(f).strip()] if isinstance(d, list) else []
    except Exception:
        return []


def _save(items: list[str]) -> None:
    config.save_text(config.MEMORY_FILE, json.dumps(items[-MAX_FACTS:], indent=1))


def add(fact: str) -> bool:
    fact = " ".join(str(fact).split())
    items = facts()
    if not fact or fact.lower() in (f.lower() for f in items):
        return False
    _save(items + [fact])
    return True


def forget(text: str) -> list[str]:
    """Remove every fact containing text. Returns what was removed."""
    t = str(text).lower().strip()
    items = facts()
    gone = [f for f in items if t and t in f.lower()]
    if gone:
        _save([f for f in items if f not in gone])
    return gone
