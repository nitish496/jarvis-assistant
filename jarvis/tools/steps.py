"""run_steps: several computer actions in ONE model turn.

Each model round trip costs about a second, while the actions themselves take a tenth of a second.
So a chain like "open Calculator, type 2+2, press return" used to cost three model turns. With run_steps
the model writes the whole chain once and it runs here, one step after another, each step still going
through the normal gates (permissions, logging, the glow). It stops at the first step that fails and says
which one.
"""
from __future__ import annotations

from jarvis.tools import registry
from jarvis.tools.registry import Tool, ToolError, register, schema

MAX_STEPS = 12


async def run_steps(steps: list) -> str:
    if not isinstance(steps, list) or not steps:
        raise ToolError("Give at least one step.")
    if len(steps) > MAX_STEPS:
        raise ToolError(f"Too many steps at once (the limit is {MAX_STEPS}).")
    done = []
    for i, st in enumerate(steps, 1):
        name = str((st or {}).get("tool", ""))
        args = (st or {}).get("input") or {}
        if name == "run_steps":
            raise ToolError("A step cannot run more steps.")
        ok, out = await registry.execute(name, args if isinstance(args, dict) else {})
        if not ok:
            done.append(f"{i}. {name}: failed, {out}")
            raise ToolError("Stopped at step " + str(i) + ". " + " | ".join(done))
        done.append(f"{i}. {name}: {out}")
    return " | ".join(done)


register(Tool("run_steps", "Do several actions in one go, in order, when you already know all of them: e.g. open an app, "
              "type, press a key. Each step is {\"tool\": name, \"input\": {...}}. Stops at the first failure and says which "
              "step. Use this instead of many separate calls for a chain of computer actions.",
              schema({"steps": {"type": "array", "items": {"type": "object"}}}, ["steps"]), "Apps", 2, run_steps,
              lambda i: f"Doing {len(i.get('steps') or [])} steps"))
