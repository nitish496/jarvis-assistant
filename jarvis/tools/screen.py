"""Eyes and a hand: look at the screen (a screenshot read by the Gemini vision model), click on
something by describing it, read the web page that is open. Needs the Screen Recording permission."""
from __future__ import annotations

import asyncio
import json
import os
import re
import tempfile

from jarvis import config
from jarvis.tools import registry
from jarvis.tools.registry import Tool, ToolError, register, schema

S = {"type": "string"}
NO_SCREEN = ("macOS is not letting me see the screen. Allow Jarvis in System Settings, Privacy and Security, "
             "Screen Recording, then restart me.")
# Clicking something that sends, pays or deletes asks first.
_RISKY_TARGET = re.compile(r"\b(send|pay|buy|purchase|order|checkout|delete|remove|confirm|submit|post|publish|"
                           r"sign out|log out|unsubscribe|transfer|install|erase|empty)\b", re.I)
BROWSERS = ("Safari", "Brave Browser", "Google Chrome", "Arc", "Microsoft Edge")


async def _shot() -> bytes:
    path = os.path.join(tempfile.gettempdir(), "jarvis_screen.jpg")
    code, out = await registry.sh(["screencapture", "-x", "-t", "jpg", path], timeout=10)
    if code != 0 or not os.path.exists(path):
        raise ToolError(NO_SCREEN)
    try:
        await registry.sh(["sips", "-Z", "1600", path], timeout=10)      # smaller = faster to read
        with open(path, "rb") as f:
            return f.read()
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


async def _vision(image: bytes, prompt: str) -> str:
    key = os.getenv("GEMINI_API_KEY", "")
    if not key:
        raise ToolError("Seeing the screen needs the Gemini key.")
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=25000))
    last: Exception | None = None
    for model in [config.GEMINI_MODEL] + list(config.GEMINI_BACKUPS):
        try:
            r = await client.aio.models.generate_content(
                model=model, contents=[types.Part.from_bytes(data=image, mime_type="image/jpeg"), prompt])
            return (r.text or "").strip()
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            last = e
    raise ToolError(f"The vision model did not answer: {str(last)[:120]}")


async def look_at_screen(question: str = "") -> str:
    q = question or "Describe what is on this screen: the app in front, and the main content."
    out = await _vision(await _shot(), q + "\nAnswer in plain short sentences. Read out exact text when asked.")
    if not out:
        raise ToolError("I could not make out the screen.")
    return out[:3000]


def _screen_size() -> tuple[float, float]:
    import Quartz
    b = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())
    return float(b.size.width), float(b.size.height)


def _click(x: float, y: float, double: bool) -> None:
    import time

    import Quartz
    for n in range(2 if double else 1):
        for kind in (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp):
            ev = Quartz.CGEventCreateMouseEvent(None, kind, (x, y), Quartz.kCGMouseButtonLeft)
            Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGMouseEventClickState, n + 1)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
            time.sleep(0.04)


async def click_on_screen(target: str, double: bool = False) -> str:
    out = await _vision(await _shot(),
                        f'Detect this on the screen: "{target}". Reply with ONLY JSON: {{"found": true or false, '
                        '"box_2d": [ymin, xmin, ymax, xmax], "label": "<the exact text or name of what you '
                        'found>"}. box_2d is normalized to 0-1000.')
    m = re.search(r"\{.*\}", out, re.S)
    try:
        d = json.loads(m.group(0)) if m else {}
        y0, x0, y1, x1 = (float(v) for v in d["box_2d"])
        d["x"], d["y"] = (x0 + x1) / 2, (y0 + y1) / 2
    except Exception:
        d = {}
    if not d.get("found") or "x" not in d:
        raise ToolError(f"I cannot see {target} on the screen.")
    w, h = _screen_size()
    x, y = max(0.0, min(1000.0, float(d["x"]))) / 1000 * w, max(0.0, min(1000.0, float(d["y"]))) / 1000 * h
    await asyncio.to_thread(_click, x, y, bool(double))
    return f"Clicked {d.get('label') or target}."


async def current_page() -> str:
    code, front = await registry.osa('tell application "System Events" to get name of first process whose '
                                     'frontmost is true')
    order = [b for b in BROWSERS if b.lower() in front.lower()] + list(BROWSERS)
    for app in order:
        code, running = await registry.osa(f'application "{app}" is running')
        if running.strip() != "true":
            continue
        tab = "current tab of front window" if app == "Safari" else "active tab of front window"
        title = "name" if app == "Safari" else "title"
        code, out = await registry.osa(f'tell application "{app}" to get (URL of {tab}) & linefeed & ({title} of {tab})')
        if code == 0 and out.strip():
            url, _, name = out.partition("\n")
            return f"{app}: {name.strip()} ({url.strip()})"
    raise ToolError("No browser window is open.")


register(Tool("look_at_screen", "Look at the user's screen and answer a question about it (what is open, read "
              "text on a page or in an app, what an error says, where something is). Use it whenever you need "
              "to SEE something, including the content of a web page that is open.",
              schema({"question": S}), "Screen", 1, look_at_screen,
              lambda i: f"Looked at the screen: {str(i.get('question', ''))[:60]}".rstrip(": ")))
register(Tool("click_on_screen", "Click something visible on the screen, described in words (a button, link, "
              "tab, field, menu item, account name). Look first if unsure it is there. Clicking something that "
              "sends, pays or deletes asks the user first.",
              schema({"target": S, "double": {"type": "boolean"}}, ["target"]), "Screen", 3, click_on_screen,
              lambda i: f"Click {i.get('target', '')}", ask=lambda i: bool(_RISKY_TARGET.search(str(i.get("target", ""))))))
register(Tool("current_page", "The address and title of the web page open in the browser.", schema(), "Screen", 1,
              current_page, lambda i: "Checked the open page"))
