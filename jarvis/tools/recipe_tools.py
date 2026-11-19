"""Save a job that worked as a recipe, and say the steps the first times."""
from __future__ import annotations

from jarvis import recipes
from jarvis.tools.registry import Tool, register, schema

S = {"type": "string"}


async def save_recipe(name: str, description: str, steps: list[str]) -> str:
    slug = recipes.save(name, description, steps)
    return f"Saved as {slug}. Next time I will already know the way."


register(Tool("save_recipe", "Remember a multi-step job that just worked, as a recipe for next time. Call it only when he "
              "says yes to 'remember this for next time', or asks you to. steps: the short actions in order.",
              schema({"name": S, "description": S, "steps": {"type": "array", "items": S}}, ["name", "description", "steps"]),
              "System", 2, save_recipe, lambda i: f"Saving recipe {i.get('name', '')}"))
