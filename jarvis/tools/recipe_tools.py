"""Save a job that worked as a recipe, and say the steps the first times."""
from __future__ import annotations

from jarvis import recipes
from jarvis.tools.registry import Tool, register, schema

S = {"type": "string"}


async def save_recipe(name: str, description: str, steps: list[str]) -> str:
    try:
        slug = recipes.save(name, description, steps)
        from jarvis.tools import registry
        recipes.save_calls(slug, registry.recorded_actions())     # the exact actions, for replay
    except ValueError:
        from jarvis.tools.registry import ToolError
        raise ToolError("I need the actual steps, in words, to save a recipe.")
    return f"Saved as {slug}. Next time I will already know the way."


register(Tool("save_recipe", "Remember a multi-step job that just worked, as a recipe for next time. Call it only when he "
              "says yes to 'remember this for next time', or asks you to. steps: the short actions in order.",
              schema({"name": S, "description": S, "steps": {"type": "array", "items": S}}, ["name", "description", "steps"]),
              "System", 2, save_recipe, lambda i: f"Saving recipe {i.get('name', '')}"))


async def _save_routine(name: str = "") -> str:
    from jarvis import routines
    steps = routines.last_offered()
    if not steps:
        return "There is no routine I offered recently, sir."
    slug = recipes.save(name or " then ".join(s.replace("_", " ") for s in steps),
                        "Saved from a routine I noticed you repeat.", list(steps))
    recipes.save_calls(slug, [])                     # new steps: never replay actions saved under this name before
    return f"Saved as {slug}. I will know that routine next time."


register(Tool("save_routine", "Save the routine Jarvis offered most recently (the one he said yes to) as a recipe. "
              "Call it only after he says yes to 'save that as a routine'.",
              schema({"name": S}, []), "System", 2, _save_routine, lambda i: "Saving the routine"))
