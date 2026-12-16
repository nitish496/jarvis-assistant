"""Control an Android phone from the Mac, over adb (Android's own debug bridge).

One-time setup on the phone: Settings > About phone > tap Build number 7 times; then Developer options >
USB debugging (or Wireless debugging). Plug in with a cable and tap Allow on the phone. Nothing is installed
on the phone.

Reading the screen uses the phone's own UI description (exact text and positions), so taps land on the
right button. Sending a message and anything that deletes or pays asks him first (see the tool levels).
"""
from __future__ import annotations

import asyncio
import re
import shlex
import shutil
import xml.etree.ElementTree as ET

from jarvis.tools.registry import Tool, ToolError, register, schema

S = {"type": "string"}
ADB = shutil.which("adb") or "/opt/homebrew/bin/adb"


async def _adb(*args: str, timeout: float = 15.0) -> str:
    proc = await asyncio.create_subprocess_exec(ADB, *args, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.STDOUT)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        raise ToolError("The phone did not answer in time.")
    text = out.decode("utf-8", "replace")
    if proc.returncode != 0:
        raise ToolError(f"adb: {text.strip()[:160]}")
    return text


async def _device() -> str:
    out = await _adb("devices")
    ready = [l.split()[0] for l in out.splitlines()[1:] if l.strip().endswith("device")]
    if not ready:
        bad = [l for l in out.splitlines()[1:] if l.strip()]
        if bad and "unauthorized" in out:
            raise ToolError("The phone is connected but has not allowed this Mac. Unlock it and tap Allow on USB debugging.")
        raise ToolError("No Android phone is connected. Plug it in with a cable and turn on USB debugging.")
    return ready[0]


async def phone_status() -> str:
    dev = await _device()
    model = (await _adb("-s", dev, "shell", "getprop", "ro.product.model")).strip()
    batt = await _adb("-s", dev, "shell", "dumpsys", "battery")
    m = re.search(r"level: (\d+)", batt)
    return f"Phone {model} is connected" + (f", battery {m.group(1)} percent." if m else ".")


async def _screen_nodes(dev: str) -> list[ET.Element]:
    await _adb("-s", dev, "shell", "uiautomator", "dump", "/sdcard/jarvis_ui.xml", timeout=20)
    xml = await _adb("-s", dev, "shell", "cat", "/sdcard/jarvis_ui.xml", timeout=20)
    try:
        root = ET.fromstring(xml[xml.index("<?xml"):] if "<?xml" in xml else xml)
    except ET.ParseError:
        raise ToolError("I could not read the phone screen.")
    return list(root.iter("node"))


def _center(bounds: str) -> tuple[int, int] | None:
    m = re.findall(r"\d+", bounds or "")
    if len(m) != 4:
        return None
    x1, y1, x2, y2 = map(int, m)
    return (x1 + x2) // 2, (y1 + y2) // 2


async def phone_screen_text() -> str:
    dev = await _device()
    texts = []
    for n in await _screen_nodes(dev):
        t = (n.get("text") or n.get("content-desc") or "").strip()
        if t and t not in texts:
            texts.append(t)
    return " | ".join(texts[:80]) or "The screen shows no readable text."


async def phone_tap(text: str) -> str:
    dev = await _device()
    want = text.strip().lower()
    if not want:
        raise ToolError("Say what to tap.")
    hits = []
    for n in await _screen_nodes(dev):
        t = (n.get("text") or n.get("content-desc") or "").strip()
        c = _center(n.get("bounds", ""))
        if t and c and want in t.lower():
            hits.append((t.lower() != want, t, c))          # an exact label first
    if not hits:
        raise ToolError(f"I cannot see {text} on the phone screen.")
    _, label, c = min(hits, key=lambda h: h[0])
    # The question is decided by the words asked for; the tap lands on the whole label. "Proceed" must not
    # tap "Proceed to pay" without asking.
    if PAY_WORDS.search(label) and not PAY_WORDS.search(text):
        raise ToolError(f"The closest match is '{label[:60]}', which pays, orders or sends. Tap it by that exact "
                        "name so he is asked first.")
    await _adb("-s", dev, "shell", "input", "tap", str(c[0]), str(c[1]))
    return f"Tapped {label[:60]} on the phone."


async def phone_type(text: str) -> str:
    dev = await _device()
    # adb hands the words to the phone's shell, so the text is quoted for it: "&", ";", "$" or "(" in a
    # message are typed, never run. `input text` itself reads %s as a space.
    await _adb("-s", dev, "shell", "input", "text", shlex.quote(text.replace(" ", "%s")))
    return "Typed on the phone. Not sent yet."


async def phone_key(key: str) -> str:
    dev = await _device()
    codes = {"back": "KEYCODE_BACK", "home": "KEYCODE_HOME", "enter": "KEYCODE_ENTER", "send": "KEYCODE_ENTER"}
    code = codes.get(key.lower().strip())
    if not code:
        raise ToolError("I only press back, home or enter on the phone.")
    await _adb("-s", dev, "shell", "input", "keyevent", code)
    return f"Pressed {key} on the phone."


async def phone_open_app(name: str) -> str:
    dev = await _device()
    out = await _adb("-s", dev, "shell", "pm", "list", "packages")
    pkgs = [l.split(":", 1)[1].strip() for l in out.splitlines() if l.startswith("package:")]
    want = name.lower().replace(" ", "")
    hit = next((p for p in pkgs if want in p.lower()), None) or next((p for p in pkgs if want.split(".")[0] in p.lower()), None)
    if not hit:
        raise ToolError(f"I cannot find an app called {name} on the phone.")
    await _adb("-s", dev, "shell", "monkey", "-p", hit, "-c", "android.intent.category.LAUNCHER", "1")
    return f"Opened {name} on the phone."


async def phone_screenshot_to_look() -> str:
    dev = await _device()
    png = await asyncio.create_subprocess_exec(ADB, "-s", dev, "exec-out", "screencap", "-p",
                                               stdout=asyncio.subprocess.PIPE)
    data, _ = await png.communicate()
    if not data:
        raise ToolError("The phone gave no screen picture.")
    from jarvis.tools import screen
    return await screen._vision(data, "This is an Android phone screen. Say what app it is and what is on it, plainly.") or ""


register(Tool("phone_status", "Check whether the Android phone is connected and its battery.", schema({}, []),
              "Personal", 1, phone_status, lambda i: "Checking the phone"))
register(Tool("phone_look", "Read what is on the Android phone screen (text on it).", schema({}, []),
              "Personal", 1, phone_screen_text, lambda i: "Reading the phone screen"))
register(Tool("phone_look_picture", "Describe the Android phone screen from a picture of it.", schema({}, []),
              "Personal", 1, phone_screenshot_to_look, lambda i: "Looking at the phone"))
register(Tool("phone_open_app", "Open an app on the Android phone by its name (e.g. WhatsApp, Gmail, Maps).",
              schema({"name": S}, ["name"]), "Personal", 2, phone_open_app, lambda i: f"Opening {i.get('name', '')} on the phone"))
PAY_WORDS = re.compile(r"\b(place order|place the order|pay|payment|checkout|confirm order|buy|book now|proceed to pay|order now|send)\b", re.I)
register(Tool("phone_tap", "Tap something on the Android phone screen by its visible text (a button, a chat name, a tab). "
              "Tapping anything that pays or places an order always asks him first.",
              schema({"text": S}, ["text"]), "Personal", 3, phone_tap, lambda i: f"Tapping {i.get('text', '')} on the phone",
              ask=lambda i: bool(PAY_WORDS.search(str(i.get("text", ""))))))
register(Tool("phone_type", "Type text into the field that is open on the Android phone. Does not send.",
              schema({"text": S}, ["text"]), "Personal", 2, phone_type, lambda i: f"Typing on the phone: {str(i.get('text', ''))[:60]}"))
register(Tool("phone_key", "Press back, home or enter on the Android phone. Enter/send asks the user first.",
              schema({"key": S}, ["key"]), "Personal", 3, phone_key, lambda i: f"Pressing {i.get('key', '')} on the phone",
              ask=lambda i: str(i.get("key", "")).lower() in ("enter", "send")))
