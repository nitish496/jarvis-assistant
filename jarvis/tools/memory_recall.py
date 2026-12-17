"""Tools to recall what he told Jarvis before: old chats and the notes about him (preferences, projects, people)."""
from __future__ import annotations

from jarvis import chatlog, memory
from jarvis.tools.registry import Tool, register, schema

S = {"type": "string"}


async def search_chats(words: str, days: int = 60) -> str:
    hits = chatlog.search(words, days=int(days or 60))
    if not hits:
        return f"Nothing in the last {days} days about: {words}."
    lines = [f"{h['day']} {h['role']}: {h['text']}" for h in hits]
    return "\n".join(lines)


async def recall(words: str) -> str:
    got = memory.context(words, limit=10, require_match=True)
    return "\n".join(f"- {t}" for t in got) or \
        "No saved note uses those words. (Notes are matched by their words: list_facts shows every note.)"


register(Tool("search_chats", "Search the old conversations saved on this Mac, by words (e.g. 'mail account', 'trip', "
              "a project name). Use when he says 'remember when', 'what did I say about', or asks about something from before.",
              schema({"words": S, "days": {"type": "integer"}}, ["words"]), "System", 1, search_chats,
              lambda i: f"Searching old chats for {i.get('words', '')}"))
register(Tool("recall", "Look up what is saved about him: his preferences, projects, people, places, routines.",
              schema({"words": S}, ["words"]), "System", 1, recall, lambda i: "Looking up what I know"))
