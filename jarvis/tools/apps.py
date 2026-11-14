"""Open and quit apps, list running apps, open websites."""
from __future__ import annotations

import difflib
import os
import re
from pathlib import Path
from typing import Optional

from jarvis.tools import registry
from jarvis.tools.registry import Tool, ToolError, aq, register, schema

APP_DIRS = ["/Applications", "/Applications/Utilities", "/System/Applications",
            "/System/Applications/Utilities", str(Path.home() / "Applications")]

ALIASES = {
    "vs code": "visual studio code", "vscode": "visual studio code", "code": "visual studio code",
    "chrome": "google chrome", "word": "microsoft word", "excel": "microsoft excel",
    "powerpoint": "microsoft powerpoint", "settings": "system settings",
    "system preferences": "system settings", "browser": "safari", "files": "finder",
}


def _installed_apps() -> dict[str, str]:
    apps: dict[str, str] = {}
    for d in APP_DIRS:
        try:
            for name in os.listdir(d):
                if name.endswith(".app"):
                    apps.setdefault(name[:-4], os.path.join(d, name))
        except OSError:
            pass
    return apps


def _match_app(name: str) -> Optional[str]:
    """The real app name closest to what was heard, or None."""
    apps = _installed_apps()
    low = {a.lower(): a for a in apps}
    want = name.strip().lower().removesuffix(".app")
    want = ALIASES.get(want, want)
    if want in low:
        return low[want]
    for a in sorted(low, key=len):  # "chrome" -> "Google Chrome"
        if want in a or (len(a) >= 5 and a in want):
            return low[a]
    close = difflib.get_close_matches(want, list(low), n=1, cutoff=0.8)
    return low[close[0]] if close else None


async def open_app(name: str) -> str:
    app = _match_app(name)
    if not app:
        raise ToolError(f"I could not find an app called {name}.")
    code, out = await registry.sh(["open", "-a", app])
    if code != 0:
        raise ToolError(f"Could not open {app}: {out}")
    return f"Opened {app}."


async def quit_app(name: str) -> str:
    app = _match_app(name) or name
    code, out = await registry.osa(f"tell application {aq(app)} to quit")
    if code != 0:
        raise ToolError(f"Could not quit {app}: {out}")
    return f"Quit {app}."


async def list_running_apps() -> str:
    code, out = await registry.osa('tell application "System Events" to get name of every process '
                                   'whose background only is false')
    if code != 0:
        raise ToolError(f"Could not list apps: {out}")
    return out


async def open_website(url: str) -> str:
    url = url.strip()
    if not re.match(r"^[a-z][a-z0-9+.-]*://", url, re.I):
        if " " in url or "." not in url:
            raise ToolError("That does not look like a web address.")
        url = "https://" + url
    if not re.match(r"^https?://", url, re.I):
        raise ToolError("Only http and https addresses can be opened.")
    code, out = await registry.sh(["open", url])
    if code != 0:
        raise ToolError(f"Could not open the site: {out}")
    return f"Opened {url}."


register(Tool("open_app", "Open a Mac app by name (fuzzy match, e.g. 'chrome').",
              schema({"name": {"type": "string"}}, ["name"]), "Apps", 2, open_app,
              lambda i: f"Opening {i.get('name', 'an app')}"))
register(Tool("quit_app", "Quit a running Mac app by name.", schema({"name": {"type": "string"}}, ["name"]),
              "Apps", 2, quit_app, lambda i: f"Quitting {i.get('name', 'an app')}"))
register(Tool("list_running_apps", "List the apps that are open right now.", schema(), "Apps", 1,
              list_running_apps, lambda i: "Listed running apps"))
register(Tool("open_website", "Open a website in the default browser.", schema({"url": {"type": "string"}}, ["url"]),
              "Web", 2, open_website, lambda i: f"Opening {i.get('url', 'a website')}"))
