"""Task list tools (the data lives in jarvis/tasks.py)."""
from __future__ import annotations

from jarvis import tasks
from jarvis.tools.registry import Tool, ToolError, register, schema


async def list_tasks(include_done: bool = False) -> str:
    items = [t for t in tasks.list_tasks() if include_done or not t["done"]]
    if not items:
        return "No open tasks."
    return "\n".join(f"{t['id']}: {t['title']}" + (f" (due {t['due']})" if t.get("due") else "") +
                     (" [done]" if t["done"] else "") for t in items)


async def add_task(title: str, due: str = "") -> str:
    if due and not tasks.parse_due(due):
        raise ToolError(f"I could not understand the date {due}.")
    t = tasks.add_task(title, due or None)
    return f"Added task {t['title']}" + (f", due {t['due']}." if t["due"] else ".")


async def complete_task(task: str) -> str:
    t = tasks.find_task(task)
    if not t:
        raise ToolError(f"No single open task matches {task}: it is missing or it matches more than one. Use more of the title or its id.")
    tasks.set_done(t["id"], True)
    return f"Marked {t['title']} as done."


def _to_delete(task: str) -> dict:
    t = tasks.find_task(task, open_only=False)
    if not t:
        raise ToolError(f"No task matches {task}.")
    return t


async def resolve_task(inp: dict) -> dict:
    """Before the question: which task, so it shows the whole title and the yes is for that one."""
    t = _to_delete(str(inp.get("task", "")))
    return {**inp, "task": t["title"], "task_id": t["id"]}


async def delete_task(task: str, task_id: str = "") -> str:
    t = _to_delete(task_id or task)
    tasks.delete_task(t["id"])
    return f"Deleted {t['title']}."


S = {"type": "string"}
register(Tool("list_tasks", "List the user's tasks (open ones by default).",
              schema({"include_done": {"type": "boolean"}}), "Tasks", 1, list_tasks, lambda i: "Listed tasks"))
register(Tool("add_task", "Add a task. due is optional: 'tomorrow', 'friday', '5 Dec' or YYYY-MM-DD.",
              schema({"title": S, "due": S}, ["title"]), "Tasks", 1, add_task,
              lambda i: f"Added task {i.get('title', '')}"))
register(Tool("complete_task", "Mark a task done. task is its id or part of its title.",
              schema({"task": S}, ["task"]), "Tasks", 1, complete_task,
              lambda i: f"Completed task {i.get('task', '')}"))
register(Tool("delete_task", "Delete a task. task is its id or part of its title.",
              schema({"task": S}, ["task"]), "Tasks", 2, delete_task,
              lambda i: f"Deleted task {i.get('task', '')}", resolve=resolve_task))
