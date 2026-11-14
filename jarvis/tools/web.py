"""Web helpers beyond the Anthropic web_search server tool: open a search in the browser."""
from __future__ import annotations

import urllib.parse

from jarvis.tools import registry
from jarvis.tools.registry import Tool, ToolError, register, schema


async def open_web_search(query: str) -> str:
    if not query.strip():
        raise ToolError("What should I search for?")
    url = "https://www.google.com/search?q=" + urllib.parse.quote_plus(query)
    code, out = await registry.sh(["open", url])
    if code != 0:
        raise ToolError(f"Could not open the browser: {out}")
    return f"Opened a search for {query}."


register(Tool("open_web_search", "Open a web search results page in the browser for the user to look at. "
              "To find facts yourself, use web_search instead.", schema({"query": {"type": "string"}}, ["query"]),
              "Web", 2, open_web_search, lambda i: f"Searching the web for {i.get('query', '')}"))
