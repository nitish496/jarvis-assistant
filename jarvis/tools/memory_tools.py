"""Tools that let Jarvis keep lasting facts about the user."""
from __future__ import annotations

from jarvis import memory
from jarvis.tools.registry import Tool, ToolError, register, schema

S = {"type": "string"}


async def remember_fact(fact: str) -> str:
    return "Saved." if memory.add(fact) else "Already known."


async def forget_fact(text: str) -> str:
    gone = memory.forget(text)
    if not gone:
        raise ToolError("Nothing saved matches that.")
    return "Forgot: " + "; ".join(gone)


async def list_facts() -> str:
    return "\n".join(memory.facts()) or "Nothing saved yet."


register(Tool("remember_fact", "Save one lasting fact about the user (name, likes, habits, which mail account is "
              "which, how they want things done). One short sentence. Not for passing details.",
              schema({"fact": S}, ["fact"]), "System", 1, remember_fact, lambda i: f"Remembered: {i.get('fact', '')}"))
register(Tool("forget_fact", "Forget saved facts that contain this text.", schema({"text": S}, ["text"]),
              "System", 2, forget_fact, lambda i: f"Forgetting {i.get('text', '')}"))
register(Tool("list_facts", "List what has been saved about the user.", schema(), "System", 1, list_facts,
              lambda i: "Looked at what I remember"))
