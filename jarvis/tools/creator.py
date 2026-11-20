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


UPLOAD_STEPS = (
    "4 to 5 emoji titles",
    "description with the hook first",
    "standard hashtags",
    "pinned comment",
    "3 thumbnail options, pick the best",
    "previous short as the related video (in Studio)",
)


def upload_titles(video: str) -> list[str]:
    v = " ".join(video.split())[:40] or "the short"
    return [f"{v}: {step}" for step in UPLOAD_STEPS]


async def upload_checklist(video: str = "") -> str:
    from jarvis import tasks
    from jarvis.tools.registry import ToolError  # noqa: F401
    have = {t["title"] for t in tasks.list_tasks() if not t.get("done")}
    made = 0
    today = tasks.today_iso()
    for title in upload_titles(video):
        if title in have:
            continue
        tasks.add_task(title, today)
        made += 1
    name = " ".join(video.split())[:40] or "the short"
    if not made:
        return f"The upload checklist for {name} is already on your list."
    return f"{made} upload steps added for {name}, due today. Posting waits for your OK."


register(Tool("upload_checklist", "Add the upload package steps for a short to the task list (titles, hook-first description, hashtags, pinned comment, thumbnails, related video). Never posts anything.",
              {"type": "object", "properties": {"video": {"type": "string"}}}, "Tasks", 1, upload_checklist,
              summary=lambda i: f"Upload checklist for {i.get('video', '')}"))
