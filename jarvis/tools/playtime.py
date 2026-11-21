"""Everyday things to do on the Mac that are not work: screenshots, dark mode, YouTube, maps, search."""
from __future__ import annotations

import datetime as dt
import urllib.parse
from pathlib import Path

from jarvis.tools import registry
from jarvis.tools.registry import Tool, ToolError, aq, register, schema

S = {"type": "string"}


async def take_screenshot() -> str:
    path = Path.home() / "Desktop" / f"Jarvis {dt.datetime.now():%Y-%m-%d %H.%M.%S}.png"
    code, out = await registry.sh(["screencapture", "-x", str(path)], timeout=10)
    if code != 0 or not path.exists():
        raise ToolError("Could not take the screenshot.")
    return f"Saved a screenshot to my desktop: {path.name}."


async def toggle_dark_mode(on: bool | None = None) -> str:
    if on is None:
        code, out = await registry.osa('tell application "System Events" to tell appearance preferences to get dark mode')
        if code != 0:
            raise ToolError("Could not read the appearance.")
        return "Dark mode is on." if out.strip() == "true" else "Dark mode is off."
    value = "true" if on else "false"
    code, out = await registry.osa(f'tell application "System Events" to tell appearance preferences to set dark mode to {value}')
    if code != 0:
        raise ToolError("Could not change the appearance.")
    return "Dark mode on." if on else "Light mode on."


async def youtube(query: str) -> str:
    q = query.strip()
    if not q:
        raise ToolError("What should I search YouTube for?")
    url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(q)
    code, out = await registry.sh(["open", url], timeout=6)
    if code != 0:
        raise ToolError(f"Could not open YouTube: {out[:120]}")
    return f"Opened YouTube results for {q}."


async def maps(destination: str, origin: str = "") -> str:
    d = destination.strip()
    if not d:
        raise ToolError("Where to?")
    params = {"daddr": d}
    if origin.strip():
        params["saddr"] = origin.strip()
    url = "https://maps.apple.com/?" + urllib.parse.urlencode(params)
    code, out = await registry.sh(["open", url], timeout=6)
    if code != 0:
        raise ToolError(f"Could not open Maps: {out[:120]}")
    return f"Opened directions to {d} in Maps."


register(Tool("take_screenshot", "Take a screenshot of the whole screen and save it to the Desktop.", schema(), "Apps", 2,
              take_screenshot, lambda i: "Taking a screenshot"))
register(Tool("toggle_dark_mode", "Switch dark mode on or off, or say which it is (leave on empty to check).",
              schema({"on": {"type": "boolean"}}), "Apps", 2, toggle_dark_mode, lambda i: "Changing the appearance"))
register(Tool("youtube", "Search YouTube and open the results in the browser (for playing a video the user wants).",
              schema({"query": S}, ["query"]), "Web", 2, youtube, lambda i: f"YouTube: {i.get('query', '')}"))
register(Tool("maps", "Open directions to a place in Apple Maps. origin is optional (default: where he is).",
              schema({"destination": S, "origin": S}, ["destination"]), "Web", 2, maps,
              lambda i: f"Directions to {i.get('destination', '')}"))
