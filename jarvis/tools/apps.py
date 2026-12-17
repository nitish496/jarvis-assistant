"""Open and quit apps, list running apps, open websites."""
from __future__ import annotations

import asyncio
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


_APP_CACHE: tuple[float, dict[str, str]] = (0.0, {})
APP_CACHE_SECONDS = 120


def _installed_apps() -> dict[str, str]:
    """The app folders are scanned at most every two minutes, not on every request."""
    import time
    global _APP_CACHE
    if time.time() - _APP_CACHE[0] < APP_CACHE_SECONDS and _APP_CACHE[1]:
        return _APP_CACHE[1]
    apps = _scan_apps()
    _APP_CACHE = (time.time(), apps)
    return apps


def _scan_apps() -> dict[str, str]:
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
    if not want:
        return None
    want = ALIASES.get(want, want)
    if want in low:
        return low[want]
    for a in sorted(low, key=len):  # "chrome" -> "Google Chrome"
        if want in a or (len(a) >= 5 and a in want):
            return low[a]
    close = difflib.get_close_matches(want, list(low), n=1, cutoff=0.8)
    return low[close[0]] if close else None


async def open_app(name: str) -> str:
    if re.search(r"\bdashboard\b", name, re.I):             # Jarvis's own window, not a guessed app
        from jarvis import config
        code, out = await registry.sh(["open", f"http://127.0.0.1:{config.PORT}/"])
        if code != 0:
            raise ToolError(f"Could not open the dashboard: {out}")
        return "Opened my dashboard."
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


async def open_website(url: str, browser: str = "") -> str:
    url = url.strip()
    if not re.match(r"^[a-z][a-z0-9+.-]*://", url, re.I):
        if " " in url or "." not in url:
            raise ToolError("That does not look like a web address.")
        url = "https://" + url
    if not re.match(r"^https?://", url, re.I):
        raise ToolError("Only http and https addresses can be opened.")
    want = (browser or "").strip()
    if want:
        # Name the browser the user asked for ("Chrome" -> Google Chrome); never the default one by accident.
        app = _match_app(want)
        if not app:
            raise ToolError(f"I could not find a browser called {want}.")
        from jarvis.tabs import UNKNOWN, front_tab, record, track
        before = await front_tab(quick=True) or UNKNOWN
        code, out = await registry.sh(["open", "-a", app, url], 10)
        if code != 0:
            raise ToolError(f"Could not open {url} in {app}: {out}")
        record(url)
        track(url, before)                               # find its tab, so it can be closed later even if it moves
        await asyncio.sleep(0.6)
        front = _front_app()
        if app.lower() not in front:
            return f"Opened {url} in {app}, but {front.strip() or 'another app'} is in front."
        return f"Opened {url} in {app}."
    from jarvis.tabs import open_page
    await open_page(url)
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


SELF_APPS = ("python", "jarvis")           # the dashboard window is a Python (pywebview) process


def _front_url(app: str) -> str:
    """The address of the tab in front, when the front app is a browser."""
    script = {"safari": 'tell application "Safari" to get URL of current tab of front window',
              "google chrome": 'tell application "Google Chrome" to get URL of active tab of front window'}.get(app)
    if not script:
        return ""
    code, out = registry._sh_sync(["osascript", "-e", script], 3, None)
    return out.strip() if code == 0 else ""


def is_self(app: str, url: str = "") -> bool:
    """Is the window in front Jarvis's own dashboard? Typing there talks to Jarvis, not to the app he meant."""
    from jarvis import config
    return any(app.startswith(a) for a in SELF_APPS) or any(
        h in url for h in (f"127.0.0.1:{config.PORT}", f"localhost:{config.PORT}"))   # JARVIS_PORT or --port


async def _guard_front() -> str:
    """The app in front, by name. Refuses when it is Jarvis's own window."""
    app = await asyncio.to_thread(_front_app)
    if is_self(app, await asyncio.to_thread(_front_url, app)):
        raise ToolError("The window in front is my own dashboard, so I did not type or press anything there. "
                        "Open or click the app he meant first (open_app, then click_on_screen), then try once more.")
    return app


def _keys_send(inp: dict) -> bool:
    keys = str(inp.get("keys", "")).lower().replace(" ", "")
    if keys.split("+")[-1] not in ("return", "enter"):
        return False
    front = _front_app()
    return not front or any(a in front for a in SENDING_APPS)


async def _clip_get() -> bytes:
    p = await asyncio.create_subprocess_exec("pbpaste", stdout=asyncio.subprocess.PIPE,
                                             stderr=asyncio.subprocess.DEVNULL)
    out, _ = await p.communicate()
    return out or b""


async def _clip_set(data: bytes) -> None:
    p = await asyncio.create_subprocess_exec("pbcopy", stdin=asyncio.subprocess.PIPE)
    await p.communicate(data)


async def paste_text(text: str) -> None:
    """Put text into the field in front through the clipboard (works for every language and is
    instant), then give the user's clipboard back."""
    old = await _clip_get()                              # raw bytes, nothing stripped
    try:
        await _clip_set(str(text).encode())
        code, out = await registry.osa('tell application "System Events" to keystroke "v" using {command down}')
        await asyncio.sleep(0.35)
    finally:                                             # the user's text comes back even on cancel or error
        await _clip_set(old)
    if code != 0:
        raise ToolError(NO_ACCESS if "not allowed" in out.lower() or "1002" in out else out[:200])


async def type_text(text: str) -> str:
    app = await _guard_front()
    where = f" into {app.title()}" if app else ""
    if len(text) > 60 or not text.isascii() or "\n" in text:
        await paste_text(text)
        return f"Typed it{where}. Not sent yet."
    code, out = await registry.osa(f'tell application "System Events" to keystroke {aq(text)}', timeout=20)
    if code != 0:
        raise ToolError(NO_ACCESS if "not allowed" in out.lower() or "1002" in out else out[:200])
    return f"Typed it{where}. Not sent yet."


async def type_into_box(box: str = "", text: str = "", send: bool = False) -> str:
    """Type into a text box in the app in front, e.g. the ChatGPT box in the browser. box is a hint
    (ChatGPT, search, message...) or empty for the lowest box. send=True also presses Return (asks first)."""
    from jarvis.tools import ax
    el = await asyncio.to_thread(ax.find_editable, box)
    if el is None:
        raise ToolError(f"I could not find a text box{' for ' + box if box else ''} in the app in front.")
    await asyncio.to_thread(ax.focus, el)
    await asyncio.sleep(0.15)
    if not await asyncio.to_thread(ax.type_unicode, text):
        raise ToolError("Could not type into the box.")
    if send:
        await asyncio.sleep(0.1)
        await asyncio.to_thread(ax.type_unicode, "\n")
        return f"Typed and sent it in {box or 'the box'}."
    return f"Typed it in {box or 'the box'}. Not sent yet."


async def press_keys(keys: str) -> str:
    parts = [p for p in str(keys).lower().replace(" ", "").split("+") if p]
    if not parts:
        raise ToolError("No key given.")
    unknown = [m for m in parts[:-1] if m not in MODS]
    if unknown:
        raise ToolError(f"I do not know the modifier {unknown[0]}. Use cmd, shift, alt or ctrl.")
    app = await _guard_front()
    key, mods = parts[-1], [MODS[m] for m in parts[:-1]]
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
    return f"Pressed {keys} in {app.title() or 'the app in front'}."


register(Tool("type_text", "Type text with the keyboard into whatever app is in front (open or focus the app "
              "first). Does not press Return.", schema({"text": {"type": "string"}}, ["text"]), "Apps", 2,
              type_text, lambda i: f"Typing: {str(i.get('text', ''))[:60]}"))
register(Tool("type_into_box", "Type into a text box inside the app in front: a website's box (e.g. box='ChatGPT'), a search "
              "box, a message box. Leave box empty for the main box at the bottom. Does not send unless send is true "
              "(sending asks the user first).", schema({"box": {"type": "string"}, "text": {"type": "string"}, "send": {"type": "boolean"}}, ["text"]),
              "Apps", 2, type_into_box, lambda i: f"Typing into {i.get('box') or 'the box'}",
              ask=lambda i: bool(i.get("send"))))
register(Tool("press_keys", "Press one key or shortcut in the app in front, e.g. 'return', 'cmd+t', 'cmd+shift+n', "
              "'tab', 'escape', 'down'. Return inside a chat or mail app asks the user first.",
              schema({"keys": {"type": "string"}}, ["keys"]), "Apps", 3, press_keys,
              lambda i: f"Press {i.get('keys', '')}", ask=_keys_send))
register(Tool("open_app", "Open a Mac app by name (fuzzy match, e.g. 'chrome').",
              schema({"name": {"type": "string"}}, ["name"]), "Apps", 2, open_app,
              lambda i: f"Opening {i.get('name', 'an app')}"))
register(Tool("quit_app", "Quit a whole running Mac app by name (every window and tab in it closes, unsaved work is lost). "
              "Never use this to close one tab or window: use close_tabs or press_keys. Asks the user first.",
              schema({"name": {"type": "string"}}, ["name"]), "Apps", 3, quit_app, lambda i: f"Quitting {i.get('name', 'an app')}"))
register(Tool("list_running_apps", "List the apps that are open right now.", schema(), "Apps", 1,
              list_running_apps, lambda i: "Listed running apps"))
register(Tool("open_website", "Open a website. Give browser (for example Chrome or Safari) when the user names one.",
              schema({"url": {"type": "string"}, "browser": {"type": "string"}}, ["url"]),
              "Web", 2, open_website, lambda i: f"Opening {i.get('url', 'a website')}"))


# ---------------------------------------------------------------- the Claude desktop app

async def _claude_chat_title() -> str:
    """The title of the chat open in the Claude app right now, read from the screen."""
    from jarvis.tools import screen
    out = await screen.look_at_screen(
        "In the Claude app, what is the title of the conversation currently open in the main area "
        "(the name at the top of the chat, not the sidebar)? Answer with the title only, or UNKNOWN.")
    return (out or "").strip().strip('"')


async def _claude_reply_state(sent_probe: str) -> str:
    """'REPLY: <text>' when Claude has answered after the user's message, else 'WAITING'."""
    from jarvis.tools import screen
    out = await screen.look_at_screen(
        f'In the Claude app: the user just sent the message starting "{sent_probe}". Has Claude (the assistant) '
        "written a reply below it that is finished (not still streaming)? If yes, answer REPLY: followed by the "
        "reply text, shortened to 200 characters. If not, answer WAITING.")
    return (out or "").strip()


async def dictate_text(text: str) -> None:
    """Type what he said into the app in front (typing mode). Never into Jarvis's own window."""
    await _guard_front()
    t = " ".join(str(text).split())
    if t:
        await paste_text(t + " ")


async def ask_claude_app(text: str, chat: str = "", code: bool = False, wait: bool = True) -> str:
    """Type a message into the Claude desktop app in the named chat (or the one already open), send it,
    and wait for Claude's answer. Refuses to type if the wrong chat is open."""
    from jarvis.tools import screen
    if not text.strip():
        raise ToolError("What should I send to Claude?")
    await open_app("Claude")
    await asyncio.sleep(1.5)
    if "claude" not in await asyncio.to_thread(_front_app):
        raise ToolError("The Claude app did not come to the front, so I typed nothing.")
    if code:                                              # Claude Code sessions sit under the Code tab
        try:
            await screen.click_target("Code tab at the top of the Claude app", False, False, "Code")
            await asyncio.sleep(1.2)
        except ToolError:
            pass                                          # already on it, or the tab reads differently
    if chat.strip():
        try:
            await screen.click_target(f"{chat} in the sidebar", False, False, chat)
        except ToolError:
            try:
                await screen.click_target("Code tab", False, False, "Code")
                await asyncio.sleep(1.0)
                await screen.click_target(f"{chat} in the sidebar", False, False, chat)
            except ToolError:
                raise ToolError(f"Claude is open but I cannot see a chat or session called {chat} in its "
                                "sidebar. I typed nothing. Ask him for the exact name.") from None
        await asyncio.sleep(1.5)
        title = await _claude_chat_title()
        if chat.strip().lower() not in title.lower():
            raise ToolError(f"I opened the Claude app but the chat in front is '{title or 'unknown'}', not {chat}. "
                            "I typed nothing. Ask him to open it, or give the exact name.")
    else:
        title = await _claude_chat_title()
    if "claude" not in await asyncio.to_thread(_front_app):
        raise ToolError("Claude lost the front before I could type, so I typed nothing.")
    await paste_text(text)
    await asyncio.sleep(0.4)
    code, out = await registry.osa('tell application "System Events" to key code 36', timeout=10)
    if code != 0:
        raise ToolError("The text is in Claude's box but I could not press Return.")
    where = f" in {title}" if title and title.upper() != "UNKNOWN" else ""
    if not wait:
        return f"Sent to the Claude app{where}."
    probe = " ".join(text.split())[:40]
    reply = ""
    for _ in range(12):                                   # up to about a minute for the answer
        await asyncio.sleep(5)
        state = await _claude_reply_state(probe)
        if state.upper().startswith("REPLY:"):
            reply = state[6:].strip()
            break
    where = f" in {title}" if title and title.upper() != "UNKNOWN" else ""
    if reply:
        return f"Claude answered{where}: {reply}"
    return (f"Sent to the Claude app{where}, but Claude has not answered yet. "
            "Tell him that; do not say it answered.")


register(Tool("ask_claude_app", "Send a message to the Claude DESKTOP APP (not the website), optionally in a chat or "
              "Claude Code session named in its sidebar. Use for 'ask Claude in the app', 'tell Claude Code to...', "
              "'go to the session X and ask it to...'. It opens the app, picks the chat, sends, and checks.",
              schema({"text": {"type": "string"}, "chat": {"type": "string"}, "code": {"type": "boolean"},
                      "wait": {"type": "boolean"}}, ["text"]), "Apps", 2,
              ask_claude_app, lambda i: f"Asking the Claude app{(' in ' + i['chat']) if i.get('chat') else ''}: "
                                        f"{str(i.get('text', ''))[:60]}"))
