"""Open and quit apps, list running apps, open websites."""
from __future__ import annotations

import asyncio
import difflib
import os
import re
from pathlib import Path
from typing import Optional

from jarvis.core import hub
from jarvis.tools import registry
from jarvis.tools.registry import NotDone, Tool, ToolError, aq, register, schema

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
    apps.setdefault("Finder", "/System/Library/CoreServices/Finder.app")     # not in any of the app folders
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


def _app_to_quit(name: str) -> str:
    """The app to quit, by whole words only: "Arc" is never Archive Utility, because unsaved work can be lost. The
    question shows this name, so what is quit is what was asked. An app that is not in the app folders keeps the name
    he said."""
    low = {a.lower(): a for a in _installed_apps()}
    want = name.strip().lower().removesuffix(".app").strip()
    want = ALIASES.get(want, want)
    if not want or want in low:
        return low.get(want, name.strip())

    def within(a: str, b: str) -> bool:
        return re.search(rf"(?<!\w){re.escape(a)}(?!\w)", b) is not None
    for a in sorted(low, key=len):
        if within(want, a) or (len(a) >= 5 and within(a, want)):
            return low[a]
    close = difflib.get_close_matches(want, list(low), n=1, cutoff=0.8)      # misheard by a letter
    return low[close[0]] if close else name.strip()


async def _is_running(app: str) -> bool:
    code, out = await registry.osa(f'application {aq(app)} is running')
    return code == 0 and out.strip().lower() == "true"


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
    app = _app_to_quit(name)
    if not app:
        raise ToolError("Which app should I quit?")
    if app.lower() not in (a.lower() for a in _installed_apps()) and not await _is_running(app):
        raise ToolError(f"I could not find an app called {name}, so I quit nothing.")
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
        front = await asyncio.to_thread(_front_app)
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
SENDING_APPS = ("messages", "whatsapp", "mail", "slack", "telegram", "discord", "signal", "teams", "outlook", "claude")
SENDING_KEYS = ("shift+cmd+d",)            # Mail's Send
# Apps that run what is typed into them. Typing there, and nearly every key, asks like run_command does. "stable" is
# how some versions of Warp are named.
SHELL_APPS = {"terminal", "iterm", "iterm2", "warp", "stable", "ghostty", "kitty", "alacritty", "wezterm", "wezterm-gui",
              "hyper", "tabby", "rio", "wave", "termius", "cool-retro-term", "xquartz", "x11", "script editor", "automator"}
SHELL_SAFE_KEYS = {"escape", "esc", "tab", "up", "down", "left", "right", "home", "end", "pageup", "pagedown",
                   "ctrl+c", "cmd+c", "cmd+t", "cmd+n", "cmd+f"}     # looking, moving and stopping, never running
# Editors with a terminal inside. Which part has the keyboard is asked of macOS (_in_editor); when it does not say so
# clearly, it may be the terminal.
CODE_APPS = {"code", "code - insiders", "visual studio code", "vscodium", "electron", "cursor", "windsurf", "zed", "nova",
             "antigravity", "positron", "rstudio", "pycharm", "intellij idea", "idea", "webstorm", "goland", "clion",
             "rubymine", "phpstorm", "rider", "datagrip", "android studio", "studio", "emacs", "macvim", "matlab"}
# Return here opens or runs whatever is chosen, or presses the main button of a macOS permission window.
LAUNCHERS = {"spotlight", "raycast", "alfred", "shortcuts", "usernotificationcenter", "securityagent",
             "coreservicesuiagent", "universalaccessauthwarn"}
SEARCH_PANELS = {"spotlight", "raycast", "alfred"}
WEB_BROWSERS = ("safari", "chrome", "brave", "arc", "edge", "firefox", "opera", "vivaldi")
# Pages where Return sends a message or a mail, or presses the Send button that Tab went to.
CHAT_PAGES = re.compile(
    r"^https?://(?:[\w-]+\.)*(?:(?:web\.whatsapp|messenger|web\.telegram|slack|web\.snapchat|chat\.reddit)\.(?:com|org)|"
    r"(?:mail|chat|messages)\.google\.com|teams\.(?:microsoft\.com|live\.com|cloud\.microsoft)|"
    r"outlook\.(?:live\.com|office\.com|office365\.com|cloud\.microsoft)|mail\.(?:yahoo|proton|zoho)\.\w+|"
    r"discord\.com/channels|instagram\.com/direct|facebook\.com/messages|(?:x|twitter)\.com/(?:messages|i/chat)|"
    r"linkedin\.com/messaging|icloud\.com/mail|reddit\.com/chat)(?=[/:?#]|$)", re.I)
# For a browser that does not tell its address (Firefox): the same pages by the title of the window.
CHAT_TITLES = re.compile(r"\b(?:whatsapp|messenger|telegram|slack|discord|microsoft teams|gmail|outlook)\b"
                         r"|\binstagram\b.*\bmessages\b|\b(?:messages|chats)\b.*\binstagram\b", re.I)
TRASH_APPS = ("finder", "mail", "outlook", "photos", "notes", "messages", "calendar", "reminders")
NO_ACCESS = ("macOS is not letting me type. Allow Jarvis in System Settings, Privacy and Security, "
             "Accessibility, then try again.")


def _front_app() -> str:
    code, out = registry._sh_sync(["osascript", "-e", 'tell application "System Events" to get name of first '
                                   'process whose frontmost is true'], 3, None)
    front = out.lower() if code == 0 else ""
    from jarvis.tools import ax
    typed_in = ax.keyboard_focus()[0]        # a search panel, or Jarvis's notch, takes the keys without coming to the front
    return typed_in if typed_in in LAUNCHERS or typed_in.startswith("jarvis") else front


SELF_APPS = ("python", "jarvis")           # the dashboard window is a Python (pywebview) process


def _front_url(app: str) -> str:
    """The address of the tab in front, when the front app is a browser."""
    script = {"safari": 'tell application "Safari" to get URL of current tab of front window'}.get(app)
    if app in ("google chrome", "brave browser", "microsoft edge", "arc", "vivaldi", "opera"):
        script = f'tell application {aq(app)} to get URL of active tab of front window'
    if not script:
        return ""
    code, out = registry._sh_sync(["osascript", "-e", script], 3, None)
    return out.strip() if code == 0 else ""


def _chat_page(app: str) -> bool:
    """Is the page in front a chat or a mail site?"""
    if not any(b in app for b in WEB_BROWSERS):
        return False
    url = _front_url(app)
    if url:
        return bool(CHAT_PAGES.match(url))
    code, out = registry._sh_sync(["osascript", "-e", f'tell application "System Events" to tell process {aq(app)} to get '
                                   'name of front window'], 3, None)
    return code == 0 and bool(CHAT_TITLES.search(out))


def _in_search() -> bool:
    """Is the keyboard in a search box or the address bar? Return there searches."""
    from jarvis.tools import ax
    _, role, words = ax.keyboard_focus()
    return role == "AXSearchField" or bool(re.search(r"^(?:smart )?search\b|address and search bar|search text field$", words))


def is_self(app: str, url: str = "") -> bool:
    """Is the window in front Jarvis's own dashboard? Typing there talks to Jarvis, not to the app he meant."""
    from jarvis import config
    return any(app.startswith(a) for a in SELF_APPS) or any(
        h in url for h in (f"127.0.0.1:{config.PORT}", f"localhost:{config.PORT}"))   # JARVIS_PORT or --port


async def _guard_front() -> str:
    """The app in front, by name. Refuses when it is Jarvis's own window."""
    app = await asyncio.to_thread(_front_app)
    if is_self(app, await asyncio.to_thread(_front_url, app)):
        raise NotDone("The window in front is my own dashboard, so I did not type or press anything there. "
                      "Open or click the app he meant first (open_app, then click_on_screen), then try once more.")
    return app


def _in_editor() -> bool:
    """True only when macOS says the keyboard is in the text editor of a code app, and not in its terminal."""
    from jarvis.tools import ax
    _, _, words = ax.keyboard_focus()
    return "editor" in words and "terminal" not in words


def is_shell(app: str) -> bool:
    return app in SHELL_APPS or app.startswith(("terminal", "iterm"))


def runs_code(app: str) -> bool:
    """Can this app run commands: a terminal, a code editor, or an app that could not be told?"""
    return not app or is_shell(app) or app in CODE_APPS


def _split_keys(keys: str) -> tuple[str, list[str]]:
    """("cmd+shift+d") -> ("d", ["cmd", "shift"]). A bare return character is the Return key."""
    text = re.sub(r"[\r\n\x03]+", "return", str(keys).lower().replace(" ", ""))
    parts = [p for p in text.split("+") if p]
    return (parts[-1], parts[:-1]) if parts else ("", [])


def _combo(key: str, mods: list[str]) -> str:
    """One spelling for each shortcut: "shift+command+D" -> "shift+cmd+d"."""
    short = {"command down": "cmd", "shift down": "shift", "option down": "opt", "control down": "ctrl"}
    have = {short.get(MODS.get(m, ""), m) for m in mods}
    return "+".join([m for m in ("ctrl", "opt", "shift", "cmd") if m in have] + [key])


def _lines(text: str) -> str:
    """The text with one kind of line break. A bare carriage return is the Return key when it is typed, so no other
    kind may slip through; other control characters are keys too (Ctrl-C, Ctrl-D) and are dropped."""
    text = re.sub(r"\r\n|[\r\x03\x0b\x0c\x85\u2028\u2029]", "\n", str(text))
    return re.sub(r"[\x00-\x08\x0e-\x1f\x7f]", "", text)


def _typing_runs(app: str, text: str) -> bool:
    """Could typing this text here run a command? In a terminal always (the question then shows the command). A line
    break is a Return in an editor's terminal, so there it asks too, and when the app is not known."""
    if is_shell(app):
        return True
    return "\n" in _lines(text) and (not app or app in LAUNCHERS or (app in CODE_APPS and not _in_editor())) or (
        bool(text) and not text.strip() and _space_sends(app))


def _space_sends(app: str) -> bool:
    """Space presses the button that Tab went to. On a chat or mail page that can be Send, unless a box has the keyboard."""
    from jarvis.tools import ax
    return ax.keyboard_focus()[1] not in (*ax.EDITABLE_ROLES, "AXSearchField") and _chat_page(app)


def _keys_risky(app: str, keys: str) -> bool:
    """Could this key or shortcut send, delete or run something in this app?"""
    key, mods = _split_keys(keys)
    combo = _combo(key, mods)
    if not key:
        return False
    if is_shell(app):
        return combo not in SHELL_SAFE_KEYS
    sends = any(a in app for a in SENDING_APPS)
    if key in ("return", "enter") or combo in ("ctrl+m", "ctrl+j"):       # Ctrl-M and Ctrl-J are Return as well
        return (not app or sends or app in LAUNCHERS or (app in CODE_APPS and not _in_editor())
                or (("cmd" in combo or "ctrl" in combo) and key in ("return", "enter")
                    and any(b in app for b in WEB_BROWSERS))              # Gmail and comment boxes send with it
                or ("shift" not in combo and "opt" not in combo and _chat_page(app) and not _in_search()))
    if combo == "space":
        return _space_sends(app)
    if key == "v" and "cmd" in combo:                                     # what is copied may end in a line break
        return not app or (app in CODE_APPS and not _in_editor())
    if combo in SENDING_KEYS:
        return not app or sends
    if key in ("delete", "backspace"):
        if "cmd" in combo:
            return not app or any(a in app for a in TRASH_APPS)
        if any(a in app for a in TRASH_APPS) and "finder" not in app:     # on a chosen mail or note it deletes it
            from jarvis.tools import ax
            return ax.keyboard_focus()[1] not in (*ax.EDITABLE_ROLES, "AXSearchField")
    return False


def _note_front() -> str:
    """The app in front, noted for the question and for the handler (see _app_for)."""
    app = _front_app()
    registry.gate()["app"] = app
    return app


def _page(url: str) -> str:
    """Which page this is, without what changes on it by itself (Gmail rewrites the end of its address)."""
    return re.split(r"[?#]", url)[0]


def _note_page(app: str) -> None:
    """In a browser the yes is for the page he saw, not for whatever page is in front when he answers."""
    registry.gate()["page"] = _page(_front_url(app))


def _asks(risky, inp: dict) -> bool:
    app = _note_front()
    yes = bool(risky(app, inp))
    if yes:
        _note_page(app)
    return yes


def _keys_send(inp: dict) -> bool:
    return _asks(lambda app, i: _keys_risky(app, str(i.get("keys", ""))), inp)


def _text_asks(inp: dict) -> bool:
    return _asks(lambda app, i: _typing_runs(app, str(i.get("text", ""))), inp)


def _box_asks(inp: dict) -> bool:
    return _asks(lambda app, i: i.get("send") or _typing_runs(app, str(i.get("text", "")).rstrip("\r\n")), inp)


async def _asked_front() -> str:
    """When he said yes to this call: the app he was asked about, brought back to the front if needed (answering on the
    dashboard puts the dashboard in front). Empty when he was not asked, or the app was not known then."""
    g = registry.gate()
    asked = g.get("app", "") if g.get("approved") else ""
    if asked and await asyncio.to_thread(_front_app) != asked:
        if asked in SEARCH_PANELS:                       # it closes when anything else is clicked, and Allow is a click
            raise ToolError(f"{asked.title()} closed when he answered, so I pressed nothing. Do not try it that way again: "
                            "open_app opens an app, find_files finds a file.")
        await registry.osa(f'tell application "System Events" to set frontmost of (first process whose name is '
                           f'{aq(asked)}) to true', timeout=5)
        await asyncio.sleep(0.3)
        now = await asyncio.to_thread(_front_app)
        if now != asked:
            raise NotDone(f"He said yes for {asked.title()}, but {now.title() or 'another app'} is in front now, so I did "
                          "nothing. Open the right app and try once more.")
    if asked and g.get("page") and _page(await asyncio.to_thread(_front_url, asked)) != g["page"]:
        raise NotDone(f"He said yes for the page {g['page'][:80]}, but another page is in front in {asked.title()} now, so I "
                      "did nothing. Bring that page back and try once more.")
    return asked


async def _app_for(risky) -> str:
    """The app that gets the keys, looked at again just before they are pressed: it may have changed since it was
    decided whether to ask. When he said yes, it must be the app he was asked about. When he was not asked, risky(app)
    must still be false."""
    asked = await _asked_front()
    app = await _guard_front()
    if asked and app != asked:
        raise NotDone(f"He said yes for {asked.title()}, but another app is in front now, so I did not type or press "
                      "anything. Open the right app and try once more.")
    blind_yes = registry.gate().get("approved") and not app      # asked because the app could not be told, and it still cannot
    if not asked and not blind_yes and await asyncio.to_thread(risky, app):
        raise NotDone(f"{app.title() or 'The app in front'} could run, send or delete something with that, and he was not "
                      "asked, so I did not type or press anything. Try once more and he will be asked.")
    return app


def _clip_items():
    """What is copied, every kind of it (an image, files, styled text), or None when macOS cannot be asked here."""
    try:
        from AppKit import NSPasteboard
        items = []
        for it in NSPasteboard.generalPasteboard().pasteboardItems() or []:
            kinds = {str(k): it.dataForType_(k) for k in it.types()}
            items.append({k: d for k, d in kinds.items() if d is not None})
        return [i for i in items if i]
    except Exception:
        return None


def _clip_put(items: list) -> bool:
    try:
        from AppKit import NSPasteboard, NSPasteboardItem
        new = []
        for kinds in items:
            it = NSPasteboardItem.alloc().init()
            for kind, data in kinds.items():
                it.setData_forType_(data, kind)
            new.append(it)
        board = NSPasteboard.generalPasteboard()
        board.clearContents()
        return bool(board.writeObjects_(new))
    except Exception:
        return False


class _Copied(bytes):
    """The copied text as bytes, which also remembers everything else that was copied with it (see _clip_items)."""
    items = None


async def _clip_get() -> bytes:
    """What is copied now. Give this same value back to _clip_set and an image or a file comes back too."""
    items = await asyncio.to_thread(_clip_items)
    p = await asyncio.create_subprocess_exec("pbpaste", stdout=asyncio.subprocess.PIPE,
                                             stderr=asyncio.subprocess.DEVNULL)
    out, _ = await p.communicate()
    copied = _Copied(out or b"")
    copied.items = items
    return copied


async def _clip_set(data: bytes) -> None:
    items = getattr(data, "items", None)
    if items and await asyncio.to_thread(_clip_put, items):
        return
    p = await asyncio.create_subprocess_exec("pbcopy", stdin=asyncio.subprocess.PIPE)
    await p.communicate(data)


async def paste_text(text: str) -> None:
    """Put text into the field in front through the clipboard (works for every language and is
    instant), then give the user's clipboard back."""
    old = await _clip_get()                              # exactly as it was: text, image or files
    try:
        await _clip_set(str(text).encode())
        code, out = await registry.osa('tell application "System Events" to keystroke "v" using {command down}')
        await asyncio.sleep(0.35)
    finally:                                             # the user's text comes back even on cancel or error
        await _clip_set(old)
    if code != 0:
        raise ToolError(NO_ACCESS if "not allowed" in out.lower() or "1002" in out else out[:200])


_TYPED = {"app": "", "text": "", "at": 0.0}             # what was typed last, for the question before a Return


def _typed(app: str, text: str) -> None:
    import time
    _TYPED.update(app=app, text=text, at=time.time())


async def type_text(text: str) -> str:
    text = _lines(text)
    app = await _app_for(lambda a: _typing_runs(a, text))
    _typed(app, text)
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
    text = _lines(text).rstrip("\n")                     # a line break at the end is a Return: only send presses that
    app = await _app_for(lambda a: bool(send) or _typing_runs(a, text))
    el = await asyncio.to_thread(ax.find_editable, box)
    if el is None:
        raise ToolError(f"I could not find a text box{' for ' + box if box else ''} in the app in front.")
    if not await asyncio.to_thread(ax.focus, el):
        raise ToolError(f"I found {box or 'the box'} but could not put the cursor in it, so I typed nothing. Click it, then "
                        "use type_text.")
    await asyncio.sleep(0.15)
    if not registry.gate().get("approved") and await asyncio.to_thread(_typing_runs, app, text):
        raise NotDone("That box may be a terminal and he was not asked, so I typed nothing. Try once more.")
    _typed(app, text)
    if "\n" in text:                                     # typed as keys, each line break would send what is above it
        await paste_text(text)
    elif not await asyncio.to_thread(ax.type_unicode, text):
        raise ToolError("Could not type into the box.")
    if send:
        await asyncio.sleep(0.1)
        await asyncio.to_thread(ax.type_unicode, "\n")
        return f"Typed and sent it in {box or 'the box'}."
    return f"Typed it in {box or 'the box'}. Not sent yet."


async def press_keys(keys: str) -> str:
    key, names = _split_keys(keys)
    if not key:
        raise ToolError("No key given.")
    unknown = [m for m in names if m not in MODS]
    if unknown:
        raise ToolError(f"I do not know the modifier {unknown[0]}. Use cmd, shift, alt or ctrl.")
    app = await _app_for(lambda a: _keys_risky(a, keys))
    mods = [MODS[m] for m in names]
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


def _asked_app(before: str) -> str:
    """" in Terminal", for a question about the keyboard; empty when no app was noted."""
    app = registry.gate().get("app", "")
    return f"{before}{app.title()}" if app else ""


def _short(text: str, n: int) -> str:
    return text if len(text) <= n else text[:n] + "…"


def _keys_more(i: dict) -> str:
    """For the question before a key: the page in front, and what was just typed there, because that is what a Return
    sends or runs."""
    import time
    app, page = registry.gate().get("app", ""), registry.gate().get("page", "")
    said = [f"page: {page}"] if page else []
    if app and _TYPED["app"] == app and time.time() - _TYPED["at"] <= 120 and _TYPED["text"]:
        said.append(f"typed there just before: {_TYPED['text']}")
    return "\n".join(said)


register(Tool("type_text", "Type text with the keyboard into whatever app is in front (open or focus the app "
              "first). Does not press Return. In a terminal it asks the user first: to run a command, use run_command.",
              schema({"text": {"type": "string"}}, ["text"]), "Apps", 2,
              type_text, lambda i: f"Typing{_asked_app(' into ')}: {_short(str(i.get('text', '')), 60)}", ask=_text_asks))
register(Tool("type_into_box", "Type into a text box inside the app in front: a website's box (e.g. box='ChatGPT'), a search "
              "box, a message box. Leave box empty for the main box at the bottom. Does not send unless send is true "
              "(sending asks the user first).", schema({"box": {"type": "string"}, "text": {"type": "string"}, "send": {"type": "boolean"}}, ["text"]),
              "Apps", 2, type_into_box,
              lambda i: f"{'Type and send' if i.get('send') else 'Typing'} in {i.get('box') or 'the box'}{_asked_app(', ')}",
              ask=_box_asks))
register(Tool("press_keys", "Press one key or shortcut in the app in front, e.g. 'return', 'cmd+t', 'cmd+shift+n', "
              "'tab', 'escape', 'down'. To open an app use open_app, not Spotlight. Keys that send, delete or run something "
              "(Return in a chat, mail or terminal app, or on such a web page) ask "
              "the user first.",
              schema({"keys": {"type": "string"}}, ["keys"]), "Apps", 3, press_keys,
              lambda i: f"Press {i.get('keys', '')}{_asked_app(' in ')}", ask=_keys_send, more=_keys_more))
register(Tool("open_app", "Open a Mac app by name (fuzzy match, e.g. 'chrome').",
              schema({"name": {"type": "string"}}, ["name"]), "Apps", 2, open_app,
              lambda i: f"Opening {i.get('name', 'an app')}"))
register(Tool("quit_app", "Quit a whole running Mac app by name (every window and tab in it closes, unsaved work is lost). "
              "Never use this to close one tab or window: use close_tabs or press_keys. Asks the user first.",
              schema({"name": {"type": "string"}}, ["name"]), "Apps", 3, quit_app,
              lambda i: f"Quitting {_app_to_quit(str(i.get('name', ''))) or 'an app'}"))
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
    blind = hub.provider == "local"                       # the screen is read by Gemini: not on the local model
    if blind and chat.strip():
        raise NotDone(f"On the local model I cannot check which chat is open, so I typed nothing. Open {chat} "
                      "yourself and ask again without a name, or say 'switch to the cloud model'.")
    await open_app("Claude")
    await asyncio.sleep(1.5)
    if "claude" not in await asyncio.to_thread(_front_app):
        raise NotDone("The Claude app did not come to the front, so I typed nothing.")
    if code:                                              # Claude Code sessions sit under the Code tab
        try:
            await screen.click_target("Code tab at the top of the Claude app", False, False, "Code")
            await asyncio.sleep(1.2)
        except ToolError:
            pass                                          # already on it, or the tab reads differently
    if chat.strip():
        try:
            await screen.click_target(f"{chat} in the sidebar", False, False, chat, check=False)
        except ToolError:
            try:
                await screen.click_target("Code tab", False, False, "Code")
                await asyncio.sleep(1.0)
                await screen.click_target(f"{chat} in the sidebar", False, False, chat, check=False)
            except ToolError:
                raise NotDone(f"Claude is open but I cannot see a chat or session called {chat} in its "
                              "sidebar. I typed nothing. Ask him for the exact name.") from None
        await asyncio.sleep(1.5)
        title = await _claude_chat_title()
        if chat.strip().lower() not in title.lower():
            raise NotDone(f"I opened the Claude app but the chat in front is '{title or 'unknown'}', not {chat}. "
                          "I typed nothing. Ask him to open it, or give the exact name.")
    else:
        title = "" if blind else await _claude_chat_title()
    if "claude" not in await asyncio.to_thread(_front_app):
        raise NotDone("Claude lost the front before I could type, so I typed nothing.")
    await paste_text(text)
    await asyncio.sleep(0.4)
    code, out = await registry.osa('tell application "System Events" to key code 36', timeout=10)
    if code != 0:
        raise ToolError("The text is in Claude's box but I could not press Return.")
    where = f" in {title}" if title and title.upper() != "UNKNOWN" else ""
    if not wait:
        return f"Sent to the Claude app{where}."
    unread = (f"Sent to the Claude app{where}, but I cannot read its answer{' on the local model' if blind else ''}. "
              "Tell him that; do not say it answered.")
    if blind:
        return unread
    probe = " ".join(text.split())[:40]
    reply = ""
    for _ in range(12):                                   # up to about a minute for the answer
        await asyncio.sleep(5)
        try:
            state = await _claude_reply_state(probe)
        except ToolError:
            return unread                                 # it has gone already: this is not a failed send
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
