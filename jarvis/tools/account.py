"""Jarvis's own housekeeping: what Claude has cost, and a backup of his data."""
from __future__ import annotations

from jarvis.tools.registry import Tool, register, schema


async def usage_report() -> str:
    from jarvis import usage
    return usage.report()


register(Tool("usage_report", "How much Claude has cost this month and today (estimated from list prices), and the "
              "monthly budget if one is set. Use for 'how much have I spent', 'what is Jarvis costing me'.",
              schema({}, []), "System", 1, usage_report, lambda i: "Checked what Claude has cost"))


async def backup_data() -> str:
    import asyncio
    from jarvis import backup
    try:
        path = await asyncio.to_thread(backup.create)
    except ValueError as e:
        from jarvis.tools.registry import ToolError
        raise ToolError(str(e))
    return f"Backed up to {path}. Keys are not in it; they stay in the .env file.{backup.left_out_note()}"


register(Tool("backup_data", "Back up what Jarvis knows about him (memory, tasks, reminders, recipes, habits, "
              "settings) to one file in Documents/Jarvis Backups. Keys are never included.",
              schema({}, []), "System", 2, backup_data, lambda i: "Backing up your Jarvis data"))
