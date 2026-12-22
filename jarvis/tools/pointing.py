"""Point at things on the screen: a ring and a label drawn over the spot, for a few seconds.

Ideas adapted from Atticus for Mac (MIT, github.com/SaarthurR/atticus-mac): "Teaches and draws... points at each
spot, one step at a time." The code here is Jarvis's own. A teaching run points at each step in turn and says
the step aloud; the user moves on with the wait between steps (it does not yet wait for a voice 'next').
"""
from __future__ import annotations

import asyncio
import json
import time

from jarvis import config, glow_control
from jarvis.tools import registry, screen
from jarvis.tools.registry import Tool, ToolError, register, schema

S = {"type": "string"}
POINTER = config.DATA_DIR / "pointer.json"
SHOW_SECONDS = 5.0


def _write(x: float, y: float, label: str, seconds: float = SHOW_SECONDS) -> None:
    POINTER.write_text(json.dumps({"x": x, "y": y, "label": label, "until": time.time() + seconds}))
    glow_control.warm(clear=False)      # the glow process draws the ring, and it leaves after an hour without work


async def point_at(target: str) -> str:
    """Find the thing on screen and point at it."""
    from jarvis.tools import ax
    el = await asyncio.to_thread(ax.find_control, target)
    if el is not None:
        pos = await asyncio.to_thread(ax.center, el)
        if pos is not None:
            _write(pos[0], pos[1], target)
            return f"Pointing at {target}."
    x, y, label = await screen.locate(target)
    _write(x, y, target)
    return f"Pointing at {target}."


async def teach(steps: list) -> str:
    """Point at each step in turn and say it aloud. steps: [{"target": "...", "say": "...", "wait": 4}]."""
    if not isinstance(steps, list) or not steps:
        raise ToolError("Give the steps: what to point at, and what to say.")
    from jarvis.core import hub
    out = []
    for i, st in enumerate(steps[:8], 1):
        target = str((st or {}).get("target", "")).strip()
        say = str((st or {}).get("say", "")).strip() or f"Step {i}: {target}."
        wait = max(2, min(20, int((st or {}).get("wait", 5))))
        try:
            await point_at(target)
        except ToolError as e:
            out.append(f"{i}. could not find {target}: {e}")
            continue
        hub.say("jarvis", say)
        hub.emit("announce", text=say)
        out.append(f"{i}. {target}")
        await asyncio.sleep(wait)
    return "Showed " + "; ".join(out)


register(Tool("point_at", "Point at something on the screen with a ring and label (a button, menu, icon, field). "
              "Use when the user asks where something is, or to show him how.", schema({"target": S}, ["target"]),
              "Screen", 1, point_at, lambda i: f"Pointing at {i.get('target', '')}"))
register(Tool("teach_steps", "Teach the user a task on screen, step by step: for each step, point at the thing and say "
              "the instruction. steps = [{\"target\": \"the Night Shift toggle\", \"say\": \"Open Display settings\", "
              "\"wait\": 5}]. Up to 8 steps.", schema({"steps": {"type": "array", "items": {"type": "object"}}},
              ["steps"]), "Screen", 1, teach, lambda i: f"Teaching {len(i.get('steps') or [])} steps"))
