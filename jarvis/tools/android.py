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

from jarvis.tools import registry
from jarvis.tools.registry import Tool, ToolError, register, schema
from jarvis.tools.riskwords import BIN, RIDES

S = {"type": "string"}
# Homebrew's folder is /opt/homebrew on Apple Silicon and /usr/local on Intel.
ADB = shutil.which("adb") or shutil.which("adb", path="/opt/homebrew/bin:/usr/local/bin") or "adb"
SHOT_SECONDS = 20.0


async def _start(*args: str, **kw):
    try:
        return await asyncio.create_subprocess_exec(ADB, *args, **kw)
    except FileNotFoundError:
        raise ToolError("adb is not installed, so I cannot reach the phone. Install it with: "
                        "brew install android-platform-tools") from None


async def _adb(*args: str, timeout: float = 15.0) -> str:
    proc = await _start(*args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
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
    # The last screen's file goes first: when the phone cannot describe a moving screen (a video), it only prints an
    # error, and the old file would be read as if it were what is on the screen now.
    await _adb("-s", dev, "shell", "rm", "-f", "/sdcard/jarvis_ui.xml")
    said = await _adb("-s", dev, "shell", "uiautomator", "dump", "/sdcard/jarvis_ui.xml", timeout=20)
    if "error" in said.lower():
        raise ToolError("The phone could not describe its screen, probably because something on it is moving (a video "
                        "or an animation). Pause it, or use phone_look_picture.")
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


async def _tap_target(dev: str, text: str) -> tuple[str, tuple[int, int]]:
    """What a tap on these words lands on: (its whole label, its place)."""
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
    return label, c


async def resolve_tap(inp: dict) -> dict:
    """Before the question about a tap that pays, sends or deletes: read the button, so the question shows all of its
    words ("Pay ₹4,999 to Shop", not "pay"). Other taps are not asked about, so they do not wait for this."""
    text = str(inp.get("text", ""))
    if not PAY_WORDS.search(text):
        return inp
    return {**inp, "text": (await _tap_target(await _device(), text))[0]}


async def phone_tap(text: str) -> str:
    dev = await _device()
    label, c = await _tap_target(dev, text)
    if registry.gate().get("approved") and label.lower() != text.strip().lower():
        raise ToolError(f"The phone screen changed: '{text[:60]}' is not on it any more, only '{label[:60]}', and he was not "
                        "asked about that. I tapped nothing.")
    # The question is decided by the words asked for; the tap lands on the whole label. "Proceed" must not
    # tap "Proceed to pay" without asking.
    if PAY_WORDS.search(label) and not PAY_WORDS.search(text):
        raise ToolError(f"The closest match is '{label[:60]}', which pays, orders, sends or deletes. Tap it by that exact "
                        "name so he is asked first.")
    await _adb("-s", dev, "shell", "input", "tap", str(c[0]), str(c[1]))
    return f"Tapped {label[:60]} on the phone."


async def phone_type(text: str) -> str:
    dev = await _device()
    # A line break or a tab would be the Enter or Tab key on the phone, and Enter sends.
    text = re.sub(r"[\x00-\x1f\x7f\x85\u2028\u2029]+", " ", text).strip()
    if not text:
        raise ToolError("There is nothing to type.")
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


async def _launchable(dev: str) -> list[str]:
    """The apps with an icon to open (not the services and add-ons that share their names)."""
    try:
        out = await _adb("-s", dev, "shell", "cmd", "package", "query-activities", "--brief",
                         "-a", "android.intent.action.MAIN", "-c", "android.intent.category.LAUNCHER")
        pkgs = re.findall(r"^\s*([\w.]+)/\S+\s*$", out, re.M)
    except ToolError:
        pkgs = []
    if not pkgs:                                 # an older Android: every package
        out = await _adb("-s", dev, "shell", "pm", "list", "packages")
        pkgs = [l.split(":", 1)[1].strip() for l in out.splitlines() if l.startswith("package:")]
    return list(dict.fromkeys(pkgs))


# Apps whose package does not say their name, or says it for another app too.
APP_PACKAGES = {
    "youtube": "com.google.android.youtube", "youtubemusic": "com.google.android.apps.youtube.music",
    "chrome": "com.android.chrome", "whatsapp": "com.whatsapp", "whatsappbusiness": "com.whatsapp.w4b",
    "gmail": "com.google.android.gm", "maps": "com.google.android.apps.maps",
    "googlemaps": "com.google.android.apps.maps", "playstore": "com.android.vending",
    "drive": "com.google.android.apps.docs", "googledrive": "com.google.android.apps.docs",
    "gpay": "com.google.android.apps.nbu.paisa.user", "googlepay": "com.google.android.apps.nbu.paisa.user",
    "photos": "com.google.android.apps.photos", "messages": "com.google.android.apps.messaging",
    "twitter": "com.twitter.android", "x": "com.twitter.android", "facebook": "com.facebook.katana",
    "messenger": "com.facebook.orca", "telegram": "org.telegram.messenger", "spotify": "com.spotify.music",
    "netflix": "com.netflix.mediaclient", "settings": "com.android.settings",
}


_PLAIN = {"android", "app", "apps", "mobile", "client", "main"}      # package words that say nothing about the app


def pick_app(name: str, pkgs: list[str]) -> tuple[str, bool]:
    """(package, sure): the app he named. sure is False when it may be another app, so the reply says what was opened."""
    want = re.sub(r"[^a-z0-9]", "", name.lower())
    if APP_PACKAGES.get(want) in pkgs:
        return APP_PACKAGES[want], True
    ranked = []
    for p in pkgs if want else []:
        parts = p.lower().split(".")
        if parts[-1] == want:
            rank = 0                              # com.google.android.youtube
        elif want in parts[1:]:
            rank = 1                              # com.instagram.android, but also ...apps.youtube.music
        elif any(x.startswith(want) for x in parts[1:]):
            rank = 2                              # com.phonepe.app for "phone pe"
        elif want in "".join(parts[1:]):
            rank = 3
        else:
            continue
        ranked.append((rank, len(parts), p))
    if not ranked:
        raise ToolError(f"I cannot find an app called {name} on the phone.")
    ranked.sort()
    best = [r for r in ranked if r[0] == ranked[0][0]]
    if len(best) > 1 and best[0][0] >= 2:
        raise ToolError(f"I am not sure which app {name} is: {', '.join(p for _, _, p in best[:4])}. Ask him which one.")
    hit = best[0][2]
    rest = hit.lower().split(".")[1:]
    return hit, want in rest and set(rest[rest.index(want) + 1:]) <= _PLAIN      # not "youtube" for ...youtube.music


async def phone_open_app(name: str) -> str:
    dev = await _device()
    hit, sure = pick_app(name, await _launchable(dev))
    await _adb("-s", dev, "shell", "monkey", "-p", hit, "-c", "android.intent.category.LAUNCHER", "1")
    return f"Opened {name} on the phone." if sure else \
        f"Opened {hit} on the phone, the closest app to {name}. Say so if that is not the one he meant."


async def phone_screenshot_to_look() -> str:
    dev = await _device()
    png = await _start("-s", dev, "exec-out", "screencap", "-p", stdout=asyncio.subprocess.PIPE)
    try:
        data, _ = await asyncio.wait_for(png.communicate(), SHOT_SECONDS)
    except asyncio.TimeoutError:
        png.kill()
        await png.communicate()                 # collect it, or it is left behind
        raise ToolError("The phone did not answer in time.")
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
# Words on a button that pays, orders, sends or deletes. A bare "Order" counts at the start of a label ("Order now",
# "Order for ₹250"), not in "Track order" or "Order history", which only show something.
PAY_WORDS = re.compile(
    r"\b(place (?:an? |the |your |my )?order|pay|payment|check ?out|confirm|buy|purchase|transfer|subscribe|send|donate|"
    r"delete|remove|erase|uninstall|clear (?:all )?(?:data|storage|history)|factory reset|(?:move to|empty) (?:the )?trash|"
    rf"{BIN}|{RIDES})\b"
    r"|^\s*(?:submit|post|book)(?: now)?\s*$"
    r"|^\s*order\b(?!\s+(?:history|details?|summary|status|tracking|id|number)\b)", re.I)
register(Tool("phone_tap", "Tap something on the Android phone screen by its visible text (a button, a chat name, a tab). "
              "Tapping anything that pays, orders, sends or deletes always asks him first.",
              schema({"text": S}, ["text"]), "Personal", 3, phone_tap, lambda i: f"Tapping {i.get('text', '')} on the phone",
              ask=lambda i: bool(PAY_WORDS.search(str(i.get("text", "")))), resolve=resolve_tap))
register(Tool("phone_type", "Type text into the field that is open on the Android phone. Does not send.",
              schema({"text": S}, ["text"]), "Personal", 2, phone_type, lambda i: f"Typing on the phone: {str(i.get('text', ''))[:60]}"))
register(Tool("phone_key", "Press back, home or enter on the Android phone. Enter/send asks the user first.",
              schema({"key": S}, ["key"]), "Personal", 3, phone_key, lambda i: f"Pressing {i.get('key', '')} on the phone",
              ask=lambda i: str(i.get("key", "")).lower().strip() in ("enter", "send")))
