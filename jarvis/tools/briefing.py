"""The daily briefing: everything Jarvis needs to catch the user up, gathered at once.

Each part is fetched side by side with its own time limit, so one slow source never holds up
the rest. The model then tells it in its own words.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import html
import re
import urllib.parse

from jarvis import tasks
from jarvis.tools import registry
from jarvis.tools.registry import Tool, ToolError, register, schema

NEWS = "https://news.google.com/rss{path}hl=en-IN&gl=IN&ceid=IN:en"
AI_QUERY = "AI (launch OR release OR model OR OpenAI OR Anthropic OR Google OR Gemini) when:2d"


async def headlines(topic: str = "", limit: int = 6) -> list[str]:
    from jarvis.tools.web import _get
    path = f"/search?q={urllib.parse.quote(topic)}&" if topic else "?"
    page = await _get(NEWS.format(path=path), timeout=10)
    out = []
    for item in re.findall(r"(?s)<item>(.*?)</item>", page):
        t = re.search(r"(?s)<title>(.*?)</title>", item)
        d = re.search(r"<pubDate>(.*?)</pubDate>", item)
        if t:
            title = html.unescape(re.sub(r"<!\[CDATA\[|\]\]>", "", t.group(1))).strip()
            out.append(f"{title}" + (f" [{d.group(1)[5:16]}]" if d else ""))
        if len(out) >= limit:
            break
    return out


async def news(topic: str = "") -> str:
    rows = await headlines(topic.strip(), 8)
    if not rows:
        raise ToolError("No news came back. Try search_web.")
    return "\n".join(rows)


async def _part(name: str, coro, limit: float) -> str:
    try:
        out = await asyncio.wait_for(coro, limit)
        return f"## {name}\n{out}"
    except asyncio.CancelledError:
        raise
    except Exception as e:  # noqa: BLE001
        return f"## {name}\n(not available: {str(e)[:80] or type(e).__name__})"


def _tasks() -> str:
    today = dt.date.today().isoformat()
    rows = [t for t in tasks.list_tasks() if not t.get("done")]
    if not rows:
        return "No open tasks."
    def line(t):
        due = t.get("due")
        mark = " (OVERDUE)" if due and due < today else " (due today)" if due == today else f" (due {due})" if due else ""
        return f"- {t['title']}{mark}"
    return "\n".join(line(t) for t in rows[:12])


async def _tool(name: str, inp: dict) -> str:
    ok, out = await registry.execute(name, inp)
    if not ok:
        raise RuntimeError(out)
    return out


async def daily_briefing() -> str:
    now = dt.datetime.now()

    async def world():
        return "\n".join(await headlines("", 6))

    async def ai():
        return "\n".join(await headlines(AI_QUERY, 7))

    parts = await asyncio.gather(
        _part("Calendar, today and tomorrow", _tool("calendar_events", {"day": "today", "days": 2}), 20),
        _part("Unread mail", _tool("check_mail", {"limit": 5}), 20),
        _part("Mail that needs attention", _tool("mail_attention", {}), 30),
        _part("Weather", _tool("weather", {}), 8),
        _part("World and India headlines", world(), 12),
        _part("AI news, last two days", ai(), 12),
    )
    head = f"## Now\n{now.strftime('%A %d %B %Y, %H:%M')}\n## Open tasks\n{_tasks()}"
    return head + "\n" + "\n".join(parts)


register(Tool("daily_briefing", "Gather everything for a briefing in one go: the date, open tasks, calendar for "
              "today and tomorrow, unread mail, weather, world headlines and AI news. Use for 'brief me', "
              "'what's new', 'catch me up', 'what's my day'.", schema(), "Web", 1, daily_briefing,
              lambda i: "Gathered the briefing"))
register(Tool("news", "Latest news headlines. topic is optional (e.g. 'AI', 'cricket', 'Hyderabad', 'OpenAI'); "
              "empty = top stories.", schema({"topic": {"type": "string"}}), "Web", 1, news,
              lambda i: f"Checked the news {i.get('topic', '')}".strip()))
