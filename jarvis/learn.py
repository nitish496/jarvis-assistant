"""Learn from ordinary talk: after an exchange, pick out the durable facts the user stated about
himself (name, studies, home, people, routines, preferences, projects) and save them to memory.

Runs in the background, after the reply is already spoken, so it never slows an answer. It uses the
Gemini key when one is set; without one it does nothing. Every failure is silent.
"""
from __future__ import annotations

import asyncio
import json
import os
import re

from jarvis import config, memory

PROMPT = (
    "You keep a memory of the user for a personal assistant. From the user's message below, list only durable facts "
    "the user stated about THEMSELVES or the people and things in their life: name, age, studies, job, home or city, "
    "family and friends, routines, lasting preferences, ongoing projects. Skip questions, commands, chit-chat, "
    "opinions about the moment, and anything the assistant said. Each fact is one short sentence starting with "
    "\"He\" or the subject, e.g. \"He lives in Warangal.\". Return ONLY a JSON array of strings, or [] if none.\n\n"
    "User's message: {said}\nAssistant's reply: {reply}"
)
MAX_FACTS = 3


def parse_facts(raw: str) -> list[str]:
    """Pull a JSON array of short strings out of a model reply. Anything else gives []."""
    m = re.search(r"\[.*\]", raw or "", re.S)
    if not m:
        return []
    try:
        items = json.loads(m.group(0))
    except Exception:
        return []
    out, seen = [], set()
    for it in items if isinstance(items, list) else []:
        s = " ".join(str(it).split())
        if 6 <= len(s) <= 200 and s.lower() not in seen:
            seen.add(s.lower())
            out.append(s)
    return out[:MAX_FACTS]


async def extract(said: str, reply: str) -> list[str]:
    key = os.getenv("GEMINI_API_KEY", "")
    if not key:
        return []
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=20000))
    r = await client.aio.models.generate_content(
        model=config.GEMINI_MODEL,
        contents=PROMPT.format(said=said[:1500], reply=reply[:800]),
        config=types.GenerateContentConfig(temperature=0.0, max_output_tokens=300))
    return parse_facts(r.text or "")


async def learn(said: str, reply: str) -> int:
    """Save what this exchange taught about the user. Returns how many facts were saved."""
    if len(said.split()) < 3:                       # "open safari" teaches nothing
        return 0
    try:
        facts = await extract(said, reply)
    except asyncio.CancelledError:
        raise
    except Exception:
        return 0
    return sum(1 for f in facts if memory.add(f))
