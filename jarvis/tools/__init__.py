"""Importing this package registers every tool."""
from jarvis.tools import registry  # noqa: F401
from jarvis.tools import agent, apps, briefing, skill_tools, files, mail, memory_tools, music, personal, screen, system, tasks_tools, web, whatsapp, inbox  # noqa: F401
from jarvis import away  # noqa: F401,E402  (its tools: away mode)


def load_all() -> None:
    """Kept for readability; the imports above already registered everything."""
