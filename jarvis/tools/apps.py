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


KEY_CODES = {"return": 36, "enter": 36, "tab": 48, "space": 49, "escape": 53, "esc": 53, "delete": 51,
             "backspace": 51, "up": 126, "down": 125, "left": 123, "right": 124, "home": 115, "end": 119,
             "pageup": 116, "pagedown": 121}
MODS = {"cmd": "command down", "command": "command down", "shift": "shift down", "alt": "option down",
        "option": "option down", "opt": "option down", "ctrl": "control down", "control": "control down"}
# Pressing Return in these apps sends a message, so that asks first.
SENDING_APPS = ("messages", "whatsapp", "mail", "slack", "telegram", "discord", "signal", "teams", "outlook")
NO_ACCESS = ("macOS is not letting me type. Allow Jarvis in System Settings, Privacy and Security, "
             "Accessibility, then try again.")


def _front_app() -> str:
    code, out = registry._sh_sync(["osascript", "-e", 'tell application "System Events" to get name of first '
                                   'process whose frontmost is true'], 3, None)
    return out.lower() if code == 0 else ""


def _keys_send(inp: dict) -> bool:
    keys = str(inp.get("keys", "")).lower().replace(" ", "")
    if keys.split("+")[-1] not in ("return", "enter"):
        return False
    front = _front_app()
    return not front or any(a in front for a in SENDING_APPS)


async def paste_text(text: str) -> None:
    """Put text into the field in front through the clipboard (works for every language and is
    instant), then give the user's clipboard back."""
    import asyncio
    code, old = await registry.sh(["pbpaste"])
    p = await asyncio.create_subprocess_exec("pbcopy", stdin=asyncio.subprocess.PIPE)
    await p.communicate(str(text).encode())
    code, out = await registry.osa('tell application "System Events" to keystroke "v" using {command down}')
    await asyncio.sleep(0.35)
    p = await asyncio.create_subprocess_exec("pbcopy", stdin=asyncio.subprocess.PIPE)
    await p.communicate(old.encode())
    if code != 0:
        raise ToolError(NO_ACCESS if "not allowed" in out.lower() or "1002" in out else out[:200])


async def type_text(text: str) -> str:
    if len(text) > 60 or not text.isascii() or "\n" in text:
        await paste_text(text)
        return "Typed it."
    code, out = await registry.osa(f'tell application "System Events" to keystroke {aq(text)}', timeout=20)
    if code != 0:
        raise ToolError(NO_ACCESS if "not allowed" in out.lower() or "1002" in out else out[:200])
    return "Typed it."


async def press_keys(keys: str) -> str:
    parts = [p for p in str(keys).lower().replace(" ", "").split("+") if p]
    if not parts:
        raise ToolError("No key given.")
    key, mods = parts[-1], [MODS[m] for m in parts[:-1] if m in MODS]
    using = f" using {{{', '.join(mods)}}}" if mods else ""
    if key in KEY_CODES:
        cmd = f"key code {KEY_CODES[key]}{using}"
    elif len(key) == 1:
        cmd = f"keystroke {aq(key)}{using}"
    else:
        raise ToolError(f"I do not know the key {key}.")
    code, out = await registry.osa(f'tell application "System Events" to {cmd}', timeout=10)
    if code != 0:
        raise ToolError(NO_ACCESS if "not allowed" in out.lower() or "1002" in out else out[:200])
    return f"Pressed {keys}."


register(Tool("type_text", "Type text with the keyboard into whatever app is in front (open or focus the app "
              "first). Does not press Return.", schema({"text": {"type": "string"}}, ["text"]), "Apps", 2,
              type_text, lambda i: f"Typing: {str(i.get('text', ''))[:60]}"))
register(Tool("press_keys", "Press one key or shortcut in the app in front, e.g. 'return', 'cmd+t', 'cmd+shift+n', "
              "'tab', 'escape', 'down'. Return inside a chat or mail app asks the user first.",
              schema({"keys": {"type": "string"}}, ["keys"]), "Apps", 3, press_keys,
              lambda i: f"Press {i.get('keys', '')}", ask=_keys_send))
register(Tool("open_app", "Open a Mac app by name (fuzzy match, e.g. 'chrome').",
              schema({"name": {"type": "string"}}, ["name"]), "Apps", 2, open_app,
              lambda i: f"Opening {i.get('name', 'an app')}"))
register(Tool("quit_app", "Quit a running Mac app by name.", schema({"name": {"type": "string"}}, ["name"]),
              "Apps", 2, quit_app, lambda i: f"Quitting {i.get('name', 'an app')}"))
register(Tool("list_running_apps", "List the apps that are open right now.", schema(), "Apps", 1,
              list_running_apps, lambda i: "Listed running apps"))
register(Tool("open_website", "Open a website in the default browser.", schema({"url": {"type": "string"}}, ["url"]),
              "Web", 2, open_website, lambda i: f"Opening {i.get('url', 'a website')}"))
