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
AI_QUERY = "AI (launch OR release OR model OR OpenAI OR Anthropic OR Google OR Gemini)"
WORLD_QUERY = "world OR India OR news"       # broad enough that a day usually has enough stories


def _when(dt_text: str):
    """pubDate as a datetime (for sorting newest first); None if it does not parse."""
    from email.utils import parsedate_to_datetime
    try:
        return parsedate_to_datetime(dt_text)
    except (TypeError, ValueError):
        return None


async def headlines(topic: str = "", limit: int = 6, within: str = "") -> list[str]:
    """Newest first. within="1d" keeps only the last day (Google News' own time filter), so a
    morning brief never repeats last week's stories."""
    from jarvis.tools.web import _get
    q = " ".join(x for x in (topic, f"when:{within}" if within else "") if x)
    path = f"/search?q={urllib.parse.quote(q)}&" if q else "?"
    page = await _get(NEWS.format(path=path), timeout=10)
    items = []
    for item in re.findall(r"(?s)<item>(.*?)</item>", page):
        t = re.search(r"(?s)<title>(.*?)</title>", item)
        d = re.search(r"<pubDate>(.*?)</pubDate>", item)
        if t:
            title = html.unescape(re.sub(r"<!\[CDATA\[|\]\]>", "", t.group(1))).strip()
            when = _when(d.group(1)) if d else None
            items.append((when, f"{title}" + (f" [{d.group(1)[5:16]}]" if d else "")))
    items.sort(key=lambda x: x[0] or dt.datetime.min.replace(tzinfo=dt.timezone.utc), reverse=True)
    return [text for _, text in items[:limit]]


async def recent(topic: str, limit: int) -> list[str]:
    """Today's stories; only if the day is thin, the last two days."""
    rows = await headlines(topic, limit, within="1d")
    if len(rows) < 3:
        rows = await headlines(topic, limit, within="2d")
    return rows


async def news(topic: str = "") -> str:
    # Today's stories first (last day, then two days); never an unfiltered search, which returns old items.
    rows = await recent(topic.strip() or WORLD_QUERY, 8)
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
        return "\n".join(await recent(WORLD_QUERY, 6))

    async def ai():
        return "\n".join(await recent(AI_QUERY, 7))

    parts = await asyncio.gather(
        _part("Calendar, today and tomorrow", _tool("calendar_events", {"day": "today", "days": 2}), 20),
        _part("Unread mail", _tool("check_mail", {"limit": 5}), 20),
        _part("Mail that needs attention", _tool("mail_attention", {}), 30),
        _part("Weather", _tool("weather", {}), 8),
        _part("World and India headlines", world(), 12),
        _part("AI news, today", ai(), 12),
        _part("WhatsApp unread", _tool("whatsapp_unread", {}), 8),
        _part("Instagram unread", _tool("instagram_unread", {}), 30),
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
