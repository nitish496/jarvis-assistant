"""Importing this package registers every tool."""
from jarvis.tools import registry  # noqa: F401
from jarvis.tools import agent, apps, briefing, skill_tools, files, mail, memory_tools, music, personal, media_control, playtime, screen, steps, windows, browser, pointing, statusbar, system, tasks_tools, standing_tools, web, whatsapp, inbox, livepage, memory_recall, phone_tools, android, recipe_tools, exams, about, night, day, ideas, creator, account  # noqa: F401
from jarvis import tabs  # noqa: F401,E402  (tabs Jarvis opened)
from jarvis import suggestions  # noqa: F401,E402  (what a yes to a suggestion runs)
from jarvis import away  # noqa: F401,E402  (its tools: away mode)
from jarvis import claudewatch  # noqa: F401,E402  (keeping tabs on Claude Code)


def load_all() -> None:
    """Kept for readability; the imports above already registered everything."""
