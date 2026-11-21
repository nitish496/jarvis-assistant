"""In-process macOS Accessibility: find menu items and controls by name, and press them.

Why: asking System Events through osascript costs about 170 ms per lookup, and every menu click did
that plus a screen read. Calling the Accessibility API in this process takes about 0.5 ms once warm.
Pressing (AXPress) needs no mouse move and no coordinates, so it works even when the item is not on
screen. Everything here degrades to None / False instead of raising, so callers can fall back to the
old screen-reading path.
"""
from __future__ import annotations

import re
import time
from typing import Optional

MAX_NODES = 1500          # cap for searching a window's contents
MSG_TIMEOUT = 0.3         # seconds an app may take to answer one Accessibility request
_TOP = ("AXMenuBar", "AXChildren", "AXTitle", "AXPosition", "AXSize", "AXRole", "AXDescription", "AXEnabled")


def _norm(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip().lower().replace("…", "...")


def frontmost_pid() -> Optional[int]:
    try:
        from AppKit import NSWorkspace
        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        return int(app.processIdentifier()) if app is not None else None
    except Exception:
        return None


def _app_element(pid: int):
    import ApplicationServices as AS
    el = AS.AXUIElementCreateApplication(pid)
    AS.AXUIElementSetMessagingTimeout(el, MSG_TIMEOUT)
    return el


def _attr(el, name: str):
    import ApplicationServices as AS
    err, val = AS.AXUIElementCopyAttributeValue(el, name, None)
    return val if err == 0 else None


def _title(el) -> str:
    for key in ("AXTitle", "AXDescription", "AXIdentifier"):
        v = _attr(el, key)
        if v:
            return str(v)
    return ""


def _children(el) -> list:
    return list(_attr(el, "AXChildren") or [])


def center(el) -> Optional[tuple[float, float]]:
    import ApplicationServices as AS
    pos, size = _attr(el, "AXPosition"), _attr(el, "AXSize")
    if pos is None or size is None:
        return None
    try:
        ok1, p = AS.AXValueGetValue(pos, AS.kAXValueCGPointType, None)
        ok2, s = AS.AXValueGetValue(size, AS.kAXValueCGSizeType, None)
    except Exception:
        return None
    if not (ok1 and ok2):
        return None
    return p.x + s.width / 2, p.y + s.height / 2


def press(el) -> bool:
    import ApplicationServices as AS
    try:
        return AS.AXUIElementPerformAction(el, "AXPress") == 0
    except Exception:
        return False


def _menu_bar_items(pid: int) -> list:
    bar = _attr(_app_element(pid), "AXMenuBar")
    return _children(bar) if bar is not None else []


def find_menu_item(path: str, pid: Optional[int] = None) -> Optional[object]:
    """'File > Save As...' -> the AXMenuItem element in the frontmost app, or None.
    Titles are matched ignoring case and the difference between '...' and '…'."""
    pid = pid or frontmost_pid()
    parts = [_norm(p) for p in re.split(r"\s*>\s*", path) if p.strip()]
    if not pid or not parts:
        return None
    level = _menu_bar_items(pid)
    node = None
    for i, want in enumerate(parts):
        hit = next((c for c in level if _norm(_title(c)) == want), None)
        if hit is None:
            # tolerate "Save As" vs "Save As...": prefix match, only if unique
            cands = [c for c in level if _norm(_title(c)) and
                     (_norm(_title(c)).startswith(want) or want.startswith(_norm(_title(c))))]
            hit = cands[0] if len(cands) == 1 else None
        if hit is None:
            return None
        node = hit
        if i < len(parts) - 1:
            # the menu under this menu bar item or menu item holds the next level
            level = []
            for c in _children(node):
                if _attr(c, "AXRole") == "AXMenu":
                    level = _children(c)
                    break
    return node


def find_control(text: str, pid: Optional[int] = None) -> Optional[object]:
    """A control whose title, description or identifier is exactly this text: first the menu bar,
    then the front window. None if there is none (or the app does not answer in time)."""
    pid = pid or frontmost_pid()
    if not pid or not text:
        return None
    want = _norm(text)
    for item in _menu_bar_items(pid):
        if _norm(_title(item)) == want:
            return item
    app = _app_element(pid)
    win = _attr(app, "AXFocusedWindow") or _attr(app, "AXMainWindow")
    if win is None:
        return None
    queue, seen = [win], 0
    while queue and seen < MAX_NODES:
        el = queue.pop(0)
        seen += 1
        if _norm(_title(el)) == want and _attr(el, "AXRole") != "AXWindow":
            return el
        queue.extend(_children(el))
    return None


def timed(fn, *a, **kw):
    """(result, seconds). Small helper for the timing checks."""
    t = time.perf_counter()
    r = fn(*a, **kw)
    return r, time.perf_counter() - t
