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
CLICKABLE = ("AXButton", "AXLink", "AXMenuItem", "AXRadioButton", "AXTab", "AXPopUpButton", "AXCheckBox")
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


_WEB_ON: set = set()     # pids where web content was already switched on


def label(el) -> str:
    """The words on a control: its title and description, and for a button or link its value too (not for a text box,
    whose value is what is written in it). An icon with none of these: its help text."""
    try:
        keys = ["AXTitle", "AXDescription"] + (["AXValue"] if _attr(el, "AXRole") in CLICKABLE else [])
        seen = [str(v) for v in (_attr(el, k) for k in keys) if v and isinstance(v, str)] or \
            [str(_attr(el, "AXHelp") or "")]
    except Exception:
        return ""
    return " ".join(dict.fromkeys(seen))


def keyboard_focus() -> tuple[str, str, str]:
    """(app, role, words) of the thing that gets the keys right now, or empty strings when macOS does not say. The app
    can differ from the one in front: Spotlight, Alfred and Raycast take the keyboard without coming to the front."""
    try:
        import ApplicationServices as AS
        from AppKit import NSRunningApplication
        system = AS.AXUIElementCreateSystemWide()
        AS.AXUIElementSetMessagingTimeout(system, MSG_TIMEOUT)
        el = _attr(system, "AXFocusedUIElement")
        if el is None:
            return "", "", ""
        err, pid = AS.AXUIElementGetPid(el, None)
        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid) if err == 0 else None
        words = " ".join(str(_attr(el, k) or "") for k in ("AXTitle", "AXDescription", "AXRoleDescription"))
        return _norm(app.localizedName()) if app is not None else "", str(_attr(el, "AXRole") or ""), _norm(words)
    except Exception:
        return "", "", ""


def ensure_web_accessibility(pid: int) -> None:
    """Chromium browsers (Chrome, Brave, Edge, Arc) build a page's accessibility tree only after an app asks for it.
    Without this the page's links and buttons are invisible to find_control. Asked once per app; a no-op elsewhere."""
    if pid in _WEB_ON:
        return
    try:
        import ApplicationServices as AS
        el = _app_element(pid)
        ok = AS.AXUIElementSetAttributeValue(el, "AXManualAccessibility", True) == 0
        AS.AXUIElementSetAttributeValue(el, "AXEnhancedUserInterface", True)
        _WEB_ON.add(pid)
        if ok:
            time.sleep(0.6)               # the page tree is built in the background; give it a moment
    except Exception:
        _WEB_ON.add(pid)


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
    Titles are matched ignoring case and a missing or extra '...' at the end."""
    pid = pid or frontmost_pid()
    parts = [_norm(p) for p in re.split(r"\s*>\s*", path) if p.strip()]
    if not pid or not parts:
        return None
    level = _menu_bar_items(pid)
    node = None
    for i, want in enumerate(parts):
        names = [(c, _norm(_title(c))) for c in level]
        bare = want.rstrip(". ")
        hit = next((c for c, n in names if n == want), None) or next((c for c, n in names if n.rstrip(". ") == bare), None)
        if hit is None:
            # tolerate "Export" for "Export as PDF...": the title may say more than asked, only if unique. Never less:
            # "Save As..." in an app without it is not "Save".
            cands = [c for c, n in names if bare and n.startswith(bare + " ")]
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
    ensure_web_accessibility(pid)
    app = _app_element(pid)
    win = _attr(app, "AXFocusedWindow") or _attr(app, "AXMainWindow")
    if win is None:
        return None
    # Pass 1: exact name. Pass 2: the text appears inside a link or button (web pages often put the label in
    # the value or in a child, e.g. "00ABC0000 (STUDENT)"). Only for labels of 4+ characters.
    for exact in (True, False):
        if not exact and len(want) < 4:
            break
        queue, seen = [win], 0
        while queue and seen < MAX_NODES:
            el = queue.pop(0)
            seen += 1
            role = _attr(el, "AXRole")
            if role == "AXWindow":
                queue.extend(_children(el))
                continue
            if exact:
                if _norm(_title(el)) == want:
                    return el
            elif role in CLICKABLE:
                texts = [_norm(_title(el)), _norm(_attr(el, "AXValue")), _norm(_attr(el, "AXDescription"))]
                if any(want in t for t in texts if t):
                    return el
            queue.extend(_children(el))
    return None


def timed(fn, *a, **kw):
    """(result, seconds). Small helper for the timing checks."""
    t = time.perf_counter()
    r = fn(*a, **kw)
    return r, time.perf_counter() - t


EDITABLE_ROLES = ("AXTextArea", "AXTextField", "AXComboBox")


def _hint_names_window(words: list, pid: int, win) -> bool:
    """True if any hint word appears in the front window's title or the app's name."""
    blob = _norm(_attr(win, "AXTitle"))
    try:
        from AppKit import NSRunningApplication
        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if app is not None:
            blob += " " + _norm(app.localizedName())
    except Exception:
        pass
    return any(w in blob for w in words)


def find_editable(hint: str = "", pid: Optional[int] = None) -> Optional[object]:
    """A text box in the front window. With a hint (e.g. 'ChatGPT', 'search', 'message'), the box whose name,
    description or placeholder contains the hint. Without one, the lowest visible text box (where chat
    and message boxes usually are). None if nothing editable is found."""
    pid = pid or frontmost_pid()
    if not pid:
        return None
    ensure_web_accessibility(pid)                # Chromium builds a page's tree only when asked
    app = _app_element(pid)
    win = _attr(app, "AXFocusedWindow") or _attr(app, "AXMainWindow")
    if win is None:
        return None
    boxes, queue, seen = [], [win], 0
    while queue and seen < 6000:
        el = queue.pop(0)
        seen += 1
        if _attr(el, "AXRole") in EDITABLE_ROLES and _attr(el, "AXEnabled") is not False:
            boxes.append(el)
        queue.extend(_children(el))
    if not boxes:
        return None
    want = _norm(hint)
    words = [w for w in re.findall(r"[a-z0-9]+", want) if w not in ("box", "field", "the", "text", "input", "bar", "message")]
    if words:
        def score(el) -> int:
            blob = " ".join(_norm(_attr(el, k)) for k in ("AXDescription", "AXPlaceholderValue", "AXTitle", "AXHelp"))
            return sum(1 for w in words if w in blob)
        best = max(boxes, key=score)
        if score(best) > 0:
            return best
        # Nothing matched the hint. Fall back to the lowest box only when the hint names this very window or
        # app (e.g. 'ChatGPT' in a ChatGPT tab, whose box is called 'Ask anything'); otherwise it is the
        # wrong page and typing there would go into the wrong box.
        if not _hint_names_window(words, pid, win):
            return None
    def bottom(el) -> float:
        c = center(el)
        return c[1] if c else -1.0
    return max(boxes, key=bottom)


def focus(el) -> bool:
    import ApplicationServices as AS
    try:
        return AS.AXUIElementSetAttributeValue(el, "AXFocused", True) == 0     # 0 is success
    except Exception:
        return False


def _utf16_chunks(text: str, limit: int) -> list:
    """Cut text into pieces of at most `limit` UTF-16 code units, never splitting a surrogate pair."""
    out, cur, n = [], [], 0
    for ch in text:
        w = 2 if ord(ch) > 0xFFFF else 1
        if cur and n + w > limit:
            out.append("".join(cur))
            cur, n = [], 0
        cur.append(ch)
        n += w
    if cur:
        out.append("".join(cur))
    return out


def type_unicode(text: str, chunk: int = 20) -> bool:
    """Type text as key events that carry the characters themselves: fast, and works for any language
    (Telugu, Hindi, emoji) because no keyboard layout is involved. Returns False if it could not post."""
    import Quartz
    try:
        for part in _utf16_chunks(text, chunk):
            units = len(part.encode("utf-16-le")) // 2         # the API counts UTF-16 units, not characters
            for down in (True, False):
                ev = Quartz.CGEventCreateKeyboardEvent(None, 0, down)
                Quartz.CGEventKeyboardSetUnicodeString(ev, units, part)
                Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
            time.sleep(0.004)
        return True
    except Exception:
        return False
