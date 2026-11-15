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


async def _capture() -> str:
    """Full-resolution screenshot on disk. The caller removes it."""
    path = os.path.join(tempfile.gettempdir(), f"jarvis_screen_{os.getpid()}_{id(object())}.jpg")
    code, out = await registry.sh(["screencapture", "-x", "-t", "jpg", path], timeout=10)
    if code != 0 or not os.path.exists(path):
        raise ToolError(NO_SCREEN)
    return path


def _read(path: str) -> bytes:
    with open(path, "rb") as f:
        return f.read()


def _rm(*paths: str) -> None:
    for p in paths:
        try:
            os.remove(p)
        except OSError:
            pass


async def _shot() -> bytes:
    path = await _capture()
    try:
        await registry.sh(["sips", "-Z", "1600", path], timeout=10)      # smaller = faster to read
        return _read(path)
    finally:
        _rm(path)


async def _vision(image: bytes, prompt: str, sharp: bool = False) -> str:
    key = os.getenv("GEMINI_API_KEY", "")
    if not key:
        raise ToolError("Seeing the screen needs the Gemini key.")
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=25000))
    last: Exception | None = None
    # sharp=True (finding where to click) puts the stronger model first; reading text uses the fast one.
    models = config.VISION_MODELS if sharp else [config.GEMINI_MODEL] + list(config.GEMINI_BACKUPS)
    for model in models:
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


def _click(x: float, y: float, double: bool = False, right: bool = False) -> None:
    import time

    import Quartz
    down, up, btn = ((Quartz.kCGEventRightMouseDown, Quartz.kCGEventRightMouseUp, Quartz.kCGMouseButtonRight)
                     if right else
                     (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp, Quartz.kCGMouseButtonLeft))
    move = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, (x, y), btn)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, move)
    time.sleep(0.08)
    for n in range(2 if double else 1):
        for kind in (down, up):
            ev = Quartz.CGEventCreateMouseEvent(None, kind, (x, y), btn)
            Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGMouseEventClickState, n + 1)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
            time.sleep(0.05)


_ASK = ('Detect this on the screen: "{t}". Reply with ONLY JSON: {{"found": true or false, "box_2d": '
        '[ymin, xmin, ymax, xmax], "label": "<the exact text or name of what you found>"}}. '
        'box_2d is normalized to 0-1000.')
ZOOM = 0.34          # second look: this fraction of the screen around the first guess, at full sharpness


def _box(out: str) -> tuple[float, float, str] | None:
    m = re.search(r"\{.*\}", out, re.S)
    try:
        d = json.loads(m.group(0)) if m else {}
        if not d.get("found"):
            return None
        y0, x0, y1, x1 = (float(v) for v in d["box_2d"])
        return (x0 + x1) / 2000, (y0 + y1) / 2000, str(d.get("label") or "")
    except Exception:
        return None


async def locate(target: str) -> tuple[float, float, str]:
    """Where is it? Returns (x, y) in screen points and what was found.

    Two looks: the whole screen for a rough position, then a sharp close-up of that area for the
    exact centre. Measured on this Mac the single look was off by up to 50 points; the close-up
    brings that to a few points."""
    full = await _capture()
    small, crop = full + ".s.jpg", full + ".c.jpg"
    try:
        await registry.sh(["sips", "-Z", "1600", full, "--out", small], timeout=10)
        first = _box(await _vision(_read(small), _ASK.format(t=target), sharp=True))
        if first is None:
            raise ToolError(f"I cannot see {target} on the screen.")
        fx, fy, label = first
        code, dims = await registry.sh(["sips", "-g", "pixelWidth", "-g", "pixelHeight", full])
        pw, ph = (int(v) for v in re.findall(r"pixel(?:Width|Height): (\d+)", dims))
        cw, ch = int(pw * ZOOM), int(ph * ZOOM)
        ox = min(max(0, int(fx * pw - cw / 2)), pw - cw)
        oy = min(max(0, int(fy * ph - ch / 2)), ph - ch)
        code, _ = await registry.sh(["sips", "-c", str(ch), str(cw), "--cropOffset", str(oy), str(ox), full,
                                     "--out", crop], timeout=10)
        nx, ny = fx, fy
        if code == 0 and os.path.exists(crop):
            second = _box(await _vision(_read(crop), _ASK.format(t=target), sharp=True))
            if second is not None:
                nx, ny = (ox + second[0] * cw) / pw, (oy + second[1] * ch) / ph
                label = second[2] or label
        w, h = _screen_size()
        return nx * w, ny * h, label
    finally:
        _rm(full, small, crop)


async def _ax_find(text: str) -> tuple[float, float] | None:
    """Exact position of a control with this exact name in the app in front, from macOS itself
    (menu bar items, buttons, links, tabs). None if there is no such control or it takes too long."""
    script = f'''
tell application "System Events"
    tell (first process whose frontmost is true)
        set hits to {{}}
        try
            set hits to (menu bar items of menu bar 1 whose name is {registry.aq(text)})
        end try
        if (count of hits) is 0 then
            with timeout of 5 seconds
                set hits to (UI elements of entire contents of front window whose name is {registry.aq(text)} or title is {registry.aq(text)} or description is {registry.aq(text)})
            end timeout
        end if
        if (count of hits) is 0 then return "NONE"
        set e to item 1 of hits
        set {{px, py}} to position of e
        set {{sw, sh}} to size of e
        return (px + sw / 2) & "," & (py + sh / 2)
    end tell
end tell'''
    code, out = await registry.osa(script, timeout=7)
    nums = re.findall(r"-?\d+(?:\.\d+)?", out) if code == 0 else []
    return (float(nums[0]), float(nums[1])) if len(nums) >= 2 else None


async def click_target(target: str, double: bool = False, right: bool = False, exact_text: str = "") -> str:
    if not exact_text:                                   # a label quoted in the description: try it as the name
        q = re.search(r'["\u201c]([^"\u201d]{1,40})["\u201d]', target)
        exact_text = q.group(1) if q else ""
    hit = await _ax_find(exact_text) if exact_text else None
    if hit:
        x, y, label = hit[0], hit[1], exact_text
    else:
        x, y, label = await locate(target)
    await asyncio.to_thread(_click, x, y, bool(double), bool(right))
    return label or target


async def click_on_screen(target: str, double: bool = False, right: bool = False, exact_text: str = "") -> str:
    return f"Clicked {await click_target(target, double, right, exact_text)}."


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
              schema({"target": S, "double": {"type": "boolean"}, "right": {"type": "boolean"},
                      "exact_text": {"type": "string", "description": "If the thing has a visible label, its exact text (e.g. Send, File, Sign in). Makes the click exact."}}, ["target"]), "Screen", 3,
              click_on_screen,
              lambda i: f"Click {i.get('target', '')}", ask=lambda i: bool(_RISKY_TARGET.search(str(i.get("target", ""))))))
register(Tool("current_page", "The address and title of the web page open in the browser.", schema(), "Screen", 1,
              current_page, lambda i: "Checked the open page"))
