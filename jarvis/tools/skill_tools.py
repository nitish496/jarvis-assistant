"""Lets Jarvis load a skill (a written method for a kind of job) before doing that job."""
from __future__ import annotations

from jarvis import skills
from jarvis.tools.registry import Tool, ToolError, register, schema


async def use_skill(name: str) -> str:
    found = skills.all_skills()
    key = name.lower().strip().replace(" ", "-")
    if key not in found:
        raise ToolError(f"No skill called {name}. There are: {', '.join(found) or 'none'}.")
    return found[key][1]


register(Tool("use_skill", "Load the written method for a kind of job (see the skills list in your instructions) "
              "and then follow it.", schema({"name": {"type": "string"}}, ["name"]), "System", 1, use_skill,
              lambda i: f"Using the {i.get('name', '')} skill"))
