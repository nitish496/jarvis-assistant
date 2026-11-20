"""Creator helpers. Script timer: how long a script takes to say, against the 55 to 70 second short."""
from __future__ import annotations

import asyncio

from jarvis import textnorm
from jarvis.tools.registry import Tool, ToolError, register

WPS = 2.6                    # narrated words per second (about 155 a minute, a steady voice-over pace)
SHORT = (55, 70)             # the length a short should land in, in seconds


def estimate(text: str, wps: float = WPS) -> tuple[int, int]:
    """(word count, seconds). Words in any script; an empty script is 0 and 0."""
    n = len(textnorm.words(text))
    return n, round(n / wps)


def verdict(seconds: int, words: int) -> str:
    lo, hi = SHORT
    if words == 0:
        return "I see no words."
    if seconds < lo:
        return f"Too short for the target by about {lo - seconds} seconds, roughly {round((lo - seconds) * WPS)} more words."
    if seconds > hi:
        return f"Too long by about {seconds - hi} seconds, cut roughly {round((seconds - hi) * WPS)} words."
    return "Right in the window."


async def _clipboard() -> str:
    p = await asyncio.create_subprocess_exec("pbpaste", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    out, _ = await asyncio.wait_for(p.communicate(), 5)
    return out.decode("utf-8", "replace")


async def script_length(text: str = "") -> str:
    src = text.strip() or (await _clipboard()).strip()
    if not src:
        raise ToolError("Give me the script, or copy it first.")
    n, sec = estimate(src)
    return f"{n} words, about {sec} seconds spoken. {verdict(sec, n)}"


register(Tool("script_length", "How long a script takes to say aloud, in words and seconds, against the 55 to 70 second short. Uses the text given, or the clipboard when none is given.",
              {"type": "object", "properties": {"text": {"type": "string"}}}, "Info", 0, script_length,
              summary=lambda i: "Timing the script"))
