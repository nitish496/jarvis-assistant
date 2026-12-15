"""Idea box for a creator: say "save idea: ..." any time, then list them or ask for one to work on.
Kept in one small file; nothing leaves the Mac."""
from __future__ import annotations

import json
import time
import uuid

from jarvis import config
from jarvis.tools.registry import Tool, ToolError, register

FILE = config.DATA_DIR / "ideas.json"
MAX = 300


def _load() -> list[dict]:
    try:
        d = json.loads(FILE.read_text(encoding="utf-8"))
        return d if isinstance(d, list) else []
    except Exception:  # noqa: BLE001
        return []


def _save(items: list[dict]) -> None:
    # Ideas already made go first when the box is full; a waiting one (the oldest is picked next) is never dropped.
    config.save_text(FILE, json.dumps(config.trim_finished(items, MAX, lambda x: x.get("used")),
                                      ensure_ascii=False, indent=1))


def add(text: str) -> dict | None:
    """Store an idea. None when the same idea is already waiting (compared without case or punctuation)."""
    from jarvis import textnorm
    t = " ".join(str(text).split())
    key = textnorm.clean(t, "")
    items = _load()
    if not key or any(textnorm.clean(x["text"], "") == key for x in items if not x.get("used")):
        return None
    item = {"id": uuid.uuid4().hex[:6], "text": t, "at": time.time(), "used": False}
    _save(items + [item])
    return item


def waiting() -> list[dict]:
    return [x for x in _load() if not x.get("used")]


def mark_used(query: str) -> dict | None:
    words = [w for w in query.lower().split() if len(w) > 1]
    items = _load()
    for x in items:
        if not x.get("used") and words and all(w in x["text"].lower() for w in words):
            x["used"] = True
            _save(items)
            return x
    return None


def card_line() -> str | None:
    """One line for the morning card: the oldest idea waiting and how many follow it. None when the box is empty."""
    w = waiting()
    if not w:
        return None
    more = f" (+{len(w) - 1} more)" if len(w) > 1 else ""
    return f"{w[0]['text'][:60]}{more}"


async def save_idea(text: str) -> str:
    if not str(text).strip():
        raise ToolError("Tell me the idea.")
    item = add(text)
    n = len(waiting())
    if item is None:
        return f"I already have that one. {n} idea{'s' if n != 1 else ''} waiting."
    return f"Saved. {n} idea{'s' if n != 1 else ''} waiting."


async def list_ideas(limit: float = 5) -> str:
    w = waiting()
    if not w:
        return "No ideas waiting. Say save idea and tell me one."
    k = max(1, min(int(limit), 15))
    return f"{len(w)} waiting. Newest: " + "; ".join(f"{i}. {x['text'][:70]}" for i, x in enumerate(reversed(w[-k:]), 1)) + "."


async def pick_idea() -> str:
    """The oldest idea that is still waiting: first in, first made, so none gets forgotten."""
    w = waiting()
    if not w:
        return "No ideas waiting."
    return f"Oldest idea waiting: {w[0]['text']}. {len(w) - 1} more after it."


async def idea_done(query: str) -> str:
    x = mark_used(query)
    if x is None:
        raise ToolError("I could not find a waiting idea with those words.")
    return f"Marked done: {x['text'][:70]}."


_S = {"type": "string"}
register(Tool("save_idea", "Save a video or content idea to the idea box (any language). Use when he says 'save idea', 'note this idea', 'idea:'.",
              {"type": "object", "properties": {"text": _S}, "required": ["text"]}, "Tasks", 1, save_idea,
              summary=lambda i: f"Saving idea: {str(i.get('text', ''))[:50]}"))
register(Tool("list_ideas", "List the ideas waiting in the idea box, newest first.",
              {"type": "object", "properties": {"limit": {"type": "number"}}}, "Info", 0, list_ideas,
              summary=lambda i: "Listing ideas"))
register(Tool("pick_idea", "Pick the oldest waiting idea to work on next ('what should I make next').",
              {"type": "object", "properties": {}}, "Info", 0, pick_idea, summary=lambda i: "Picking an idea"))
register(Tool("idea_done", "Mark an idea as made, by a few words from it.",
              {"type": "object", "properties": {"query": _S}, "required": ["query"]}, "Tasks", 1, idea_done,
              summary=lambda i: f"Idea done: {i.get('query', '')}"))
