"""Status-bar icons on the right of the menu bar (Wi-Fi, Battery, Sound, Bluetooth, Clock and the
icons of other apps).

Clicking these by sight took 5-6 s (two vision looks), because macOS does not show the system icons
to Accessibility in the usual place. So the common ones are answered and changed with direct system
commands (fast, exact), and other apps' icons are found in their own Accessibility extras menu bar
(AXExtrasMenuBar) and pressed. Anything not found returns None so the caller can fall back.
"""
from __future__ import annotations

import asyncio
import re
from typing import Optional

from jarvis.tools import ax, registry
from jarvis.tools.registry import Tool, ToolError, register, schema

S = {"type": "string"}
SYSTEM_PANES = {
    "bluetooth": "x-apple.systempreferences:com.apple.BluetoothSettings",
    "wifi": "x-apple.systempreferences:com.apple.Network-Settings.extension",
    "sound": "x-apple.systempreferences:com.apple.Sound-Settings.extension",
    "battery": "x-apple.systempreferences:com.apple.Battery-Settings.extension",
    "control center": "x-apple.systempreferences:com.apple.ControlCenter-Settings.extension",
}


_FILLER = {"the", "a", "my", "icon", "menu", "bar", "status", "item", "button", "please"}
_KINDS = {
    "battery": {"battery", "batteries", "power", "charge", "charging"},
    "sound": {"sound", "volume", "speaker", "speakers", "audio"},
    "clock": {"clock", "time", "date"},
}


def _which(name: str) -> Optional[str]:
    n = name.lower()
    if re.search(r"wi-?fi|airport|wireless", n):
        return "wifi"
    if re.search(r"blue ?tooth", n):
        return "bluetooth"
    # Battery, sound and clock only when the whole name is a plain system name, so other apps' icons
    # ("Time Machine", "Software Update", "Audio Hijack") are pressed instead of answered with the time.
    tokens = [t for t in re.findall(r"[a-z0-9]+", n) if t not in _FILLER and t != "and"]
    if tokens:
        for kind, words in _KINDS.items():
            if all(t in words for t in tokens):
                return kind
    return None


_WIFI_DEV: list = []


async def _wifi_device() -> str:
    """The Wi-Fi network device (en0 on most laptops, en1 on desktops with built-in Ethernet), cached."""
    if _WIFI_DEV:
        return _WIFI_DEV[0]
    code, out = await registry.sh(["networksetup", "-listallhardwareports"], timeout=4)
    if code == 0:
        m = re.search(r"Hardware Port:\s*(?:Wi-Fi|AirPort)\s*\n\s*Device:\s*(\S+)", out)
        if m:
            _WIFI_DEV.append(m.group(1))
            return m.group(1)
    return "en0"


async def _wifi_on() -> Optional[bool]:
    code, out = await registry.sh(["networksetup", "-getairportpower", await _wifi_device()], timeout=4)
    if code != 0:
        return None
    return out.strip().lower().endswith(": on")


async def wifi(on: Optional[bool] = None) -> str:
    if on is None:
        state = await _wifi_on()
        if state is None:
            raise ToolError("I could not read the Wi-Fi state.")
        return "Wi-Fi is on." if state else "Wi-Fi is off."
    code, out = await registry.sh(["networksetup", "-setairportpower", await _wifi_device(), "on" if on else "off"], timeout=8)
    if code != 0:
        raise ToolError(f"Could not change Wi-Fi: {out[:160]}")
    return "Wi-Fi is on now." if on else "Wi-Fi is off now."


async def battery() -> str:
    code, out = await registry.sh(["pmset", "-g", "batt"], timeout=4)
    if code != 0 or "%" not in out:
        raise ToolError("I could not read the battery.")
    pct = re.search(r"(\d+)%", out)
    state = "plugged in" if "AC Power" in out else "on battery"
    left = re.search(r"(\d+:\d+) remaining", out)
    tail = f", {left.group(1)} left" if left else ""
    return f"Battery {pct.group(1) if pct else '?'} percent, {state}{tail}."


async def open_pane(kind: str) -> str:
    url = SYSTEM_PANES.get(kind)
    if not url:
        raise ToolError("I do not have a settings page for that.")
    code, out = await registry.sh(["open", url], timeout=6)
    if code != 0:
        raise ToolError(f"Could not open that settings page: {out[:120]}")
    return f"Opened {kind} settings."


_EXTRAS: tuple[float, list] = (0.0, [])        # (time, [(app name, pid, item)]) short cache
EXTRAS_SECONDS = 60


_HELPER = re.compile(r"web content|networking|graphics and media|renderer|helper|xpc|\(cached\)", re.I)


def _scan_extras() -> list:
    """Every status-bar item of every running app that has one, with the app's name. Skips background
    helpers (activation policy prohibited) and apps with no extras menu bar."""
    from AppKit import NSWorkspace
    out = []
    for app in NSWorkspace.sharedWorkspace().runningApplications():
        name = str(app.localizedName() or "")
        if app.activationPolicy() == 2 or _HELPER.search(name):
            continue                              # helpers (e.g. Safari Web Content) never own a status icon
        pid = int(app.processIdentifier())
        extras = ax._attr(ax._app_element(pid), "AXExtrasMenuBar")
        if extras is None:
            continue
        for item in ax._children(extras):
            out.append((name, pid, item))
    return out


def _item_names(app_name: str, item) -> list[str]:
    names = [ax._title(item), ax._attr(item, "AXDescription"), ax._attr(item, "AXHelp"), ax._attr(item, "AXIdentifier")]
    names = [ax._norm(n) for n in names if n]
    if app_name:
        names.append(ax._norm(app_name))           # e.g. Docker Desktop's icon has no text; its app name matches
    return [n for n in names if n]


async def press_extra(name: str) -> bool:
    """Press another app's status-bar icon whose name, description or app name matches the request."""
    import time as _t

    def run() -> bool:
        global _EXTRAS
        want = ax._norm(name)
        if not want:
            return False
        fresh = False
        if _t.time() - _EXTRAS[0] > EXTRAS_SECONDS or not _EXTRAS[1]:
            _EXTRAS = (_t.time(), _scan_extras())
            fresh = True
        def search() -> bool:
            for app_name, _pid, item in _EXTRAS[1]:
                names = _item_names(app_name, item)
                if any(want == n or (len(want) >= 3 and want in n) for n in names):
                    if ax.press(item):
                        return True
            return False
        if search():
            return True
        # A miss on a cached list may only mean the app started after the last scan: rescan once and retry.
        if not fresh:
            _EXTRAS = (_t.time(), _scan_extras())
            return search()
        return False
    return await asyncio.to_thread(run)


async def status_item(name: str, action: str = "") -> str:
    """Use a status-bar icon: 'Wi-Fi', 'battery', 'sound', 'bluetooth', 'clock' or another app's icon.
    action (optional): 'on', 'off' (Wi-Fi), or leave empty to read it / open its settings."""
    kind = _which(name)
    act = (action or "").lower()
    if kind == "wifi":
        if act in ("on", "off"):
            return await wifi(act == "on")
        return await wifi()
    if kind == "battery":
        return await battery()
    if kind == "clock":
        from jarvis.tools import system
        return await system.get_time()
    if kind in ("bluetooth", "sound"):
        if kind == "sound" and act:
            from jarvis.tools import music
            return await music.set_volume(level=int(act)) if act.isdigit() else "Say a number for the volume."
        return await open_pane(kind)
    if await press_extra(name):
        return f"Clicked the {name} icon."
    raise ToolError(f"I could not find a {name} icon in the menu bar.")


register(Tool("status_item", "Use an icon in the menu bar on the right: Wi-Fi (action on or off), battery (reads it), "
              "sound, bluetooth (opens its settings), clock, or any other app's icon by name. Fast, no screen reading.",
              schema({"name": S, "action": S}, ["name"]), "Screen", 2, status_item,
              lambda i: f"Using the {i.get('name', '')} icon",
              ask=lambda i: str(i.get("action", "")).lower() == "off"))
