"""Arrange windows and search files by what is inside them.

Ideas adapted from Atticus for Mac (MIT, github.com/SaarthurR/atticus-mac); the code here is Jarvis's own.
  - arrange_windows: "Spotify on the left, Chrome on the right": moves and sizes an app's front window
    through macOS Accessibility, in one call.
  - search_content: "find my notes about the Tokyo trip": Spotlight searches inside documents, not only names.
"""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

from jarvis.tools import registry
from jarvis.tools.registry import Tool, ToolError, register, schema

S = {"type": "string"}
LAYOUTS = {"left": (0, 0, 0.5, 1), "right": (0.5, 0, 0.5, 1), "top": (0, 0, 1, 0.5), "bottom": (0, 0.5, 1, 0.5),
           "full": (0, 0, 1, 1), "maximize": (0, 0, 1, 1), "center": (0.2, 0.1, 0.6, 0.8)}


def _screen() -> tuple[float, float, float, float]:
    import Quartz
    b = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())
    return float(b.origin.x), float(b.origin.y), float(b.size.width), float(b.size.height)


def _place(app_name: str, layout: str) -> bool:
    """Move and size the front window of the named running app. True if it worked."""
    import AppKit
    import ApplicationServices as AS
    from Foundation import NSMakePoint, NSMakeSize
    want = app_name.strip().lower()
    apps = [a for a in AppKit.NSWorkspace.sharedWorkspace().runningApplications()
            if a.localizedName() and want in a.localizedName().lower()]
    if not apps:
        return False
    # the app itself before its helpers ("Google Chrome Helper" also matches "chrome" but has no window)
    apps.sort(key=lambda a: (a.localizedName().lower() != want, len(a.localizedName())))
    wins = None
    for a in apps:
        el = AS.AXUIElementCreateApplication(int(a.processIdentifier()))
        err, found = AS.AXUIElementCopyAttributeValue(el, "AXWindows", None)
        if err == 0 and found:
            wins = found
            break
    if not wins:
        return False
    x0, y0, w, h = _screen()
    fx, fy, fw, fh = LAYOUTS[layout]
    pos = AS.AXValueCreate(AS.kAXValueCGPointType, NSMakePoint(x0 + fx * w, y0 + fy * h))
    size = AS.AXValueCreate(AS.kAXValueCGSizeType, NSMakeSize(fw * w, fh * h))
    win = wins[0]
    AS.AXUIElementSetAttributeValue(win, "AXPosition", pos)
    AS.AXUIElementSetAttributeValue(win, "AXSize", size)
    return True


async def arrange_windows(placements: list) -> str:
    if not isinstance(placements, list) or not placements:
        raise ToolError("Say which app goes where, for example left and right.")
    done, missed = [], []
    for p in placements[:4]:
        app = str((p or {}).get("app", "")).strip()
        where = str((p or {}).get("where", "full")).strip().lower()
        if where not in LAYOUTS:
            missed.append(f"{app} (I do not know '{where}')")
            continue
        if not app:
            continue
        ok = await asyncio.to_thread(_place, app, where)
        (done if ok else missed).append(f"{app} {where}" if ok else f"{app} (not open or no window)")
    if not done:
        raise ToolError("I could not place any window: " + ", ".join(missed))
    msg = "Arranged " + ", ".join(done) + "."
    return msg + (" Not placed: " + ", ".join(missed) + "." if missed else "")


async def search_content(query: str, folder: str = "") -> str:
    q = query.strip()
    if not q:
        raise ToolError("What should I look for inside the files?")
    args = ["mdfind"] + (["-onlyin", str(Path(os.path.expanduser(folder)))] if folder else []) + [q]
    code, out = await registry.sh(args, timeout=15)
    if code != 0:
        raise ToolError("Spotlight could not search right now.")
    hits = [p.strip() for p in out.splitlines() if p.strip().startswith("/")][:8]   # only paths; mdfind also logs
    if not hits:
        return f"Nothing on this Mac mentions {q}."
    home = str(Path.home())
    lines = [p.replace(home, "~") for p in hits]
    return f"Found {len(hits)} files that mention {q}:\n" + "\n".join(lines)


register(Tool("arrange_windows", "Move and size app windows on the screen, e.g. [{'app': 'Spotify', 'where': 'left'}, "
              "{'app': 'Chrome', 'where': 'right'}]. where: left, right, top, bottom, full, maximize, center. "
              "Harmless, no question.",
              schema({"placements": {"type": "array", "items": {"type": "object"}}}, ["placements"]), "Apps", 2,
              arrange_windows, lambda i: "Arranging windows"))
register(Tool("search_content", "Find files on this Mac by what is INSIDE them (words in a document, email or note), "
              "not only by name. Optional folder.", schema({"query": S, "folder": S}, ["query"]), "Files", 1,
              search_content, lambda i: f"Searching files for {i.get('query', '')}"))
