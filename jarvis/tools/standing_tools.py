"""Tools for standing jobs: ask Jarvis to keep working on something on a schedule."""
from __future__ import annotations

from jarvis import names, standing
from jarvis.tools.registry import Tool, ToolError, register, schema

S = {"type": "string"}
N = {"type": "number"}


async def add_standing_job(goal: str, every_hours: float = 24) -> str:
    try:
        item = standing.add(goal, every_hours)
    except ValueError as e:
        raise ToolError(str(e))
    return f"Standing job set: {item['goal'][:80]}, every {item['every_hours']:g} hours. Its reports will wait in your queue."


async def list_standing_jobs() -> str:
    items = standing.list_standing()
    if not items:
        return "No standing jobs yet."
    return "; ".join(f"{x['goal'][:60]} (every {x['every_hours']:g} h)" for x in items)


def _to_remove(goal: str) -> dict:
    """By its id, its whole goal, or a part of the goal that only one job has."""
    def norm(t) -> str:                      # spaces and line breaks in the saved goal must not stop a match
        return " ".join(str(t).lower().split())
    want = norm(goal)
    items = standing.list_standing()
    hit = next((x for x in items if want and want in (norm(x["id"]), norm(x["goal"]))), None)
    if hit is None:
        part = [x for x in items if want and want in norm(x["goal"])]
        if len(part) > 1:
            raise ToolError("More than one standing job matches that: "
                            + "; ".join(x["goal"][:60] for x in part[:4]) + ". Which one?")
        hit = part[0] if part else None
    if hit is None:
        raise ToolError("No standing job matches that.")
    return hit


async def resolve_job(inp: dict) -> dict:
    """Before the question: which job, so it shows the whole goal and the yes is for that one."""
    return {**inp, "goal": _to_remove(str(inp.get("goal", "")))["goal"]}


async def remove_standing_job(goal: str) -> str:
    hit = _to_remove(goal)
    if not standing.remove(hit["id"]):
        raise ToolError("No standing job matches that.")
    return f"Standing job removed: {hit['goal'][:80]}."


register(Tool("add_standing_job", "Give Jarvis a standing job: a goal he works on by himself every so many hours, "
              "reporting to the user's queue. Use when the user asks him to keep doing or checking something regularly.",
              schema({"goal": S, "every_hours": N}, ["goal"]), "Tasks", 3, add_standing_job,
              lambda i: f"Setting a standing job: {names.short(i.get('goal', ''))}"))
register(Tool("list_standing_jobs", "List the standing jobs Jarvis is working on regularly.",
              schema({}), "Tasks", 1, list_standing_jobs, lambda i: "Listing standing jobs"))
register(Tool("remove_standing_job", "Stop a standing job (by part of its goal).",
              schema({"goal": S}, ["goal"]), "Tasks", 3, remove_standing_job,
              lambda i: f"Removing standing job: {names.short(i.get('goal', ''))}", resolve=resolve_job))
