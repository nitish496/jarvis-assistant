"""A soft blue border around the screen edges while Jarvis is working on the screen.

Runs as its own small process (so it never blocks Jarvis). It is switched on and off by a flag file:
present = border shown, absent = hidden. The border ignores the mouse, so clicks go through to the app
underneath. Started on demand by jarvis.glow_control; if it cannot start, Jarvis just works without it.
"""
from __future__ import annotations

import math
import os
import time

from jarvis import config

FLAG = config.DATA_DIR / "glow.on"
PID = config.DATA_DIR / "glow.pid"
POINTER = config.DATA_DIR / "pointer.json"     # {"x","y","label","until"}: a ring drawn at a spot on screen
ACCENT = (0.25, 0.75, 1.0)
LEASE_SECONDS = 3.0      # the flag must be refreshed this often to stay visible


def _pointer() -> dict | None:
    """The spot to point at, while it is still fresh; None when nothing should be drawn."""
    import json
    try:
        d = json.loads(POINTER.read_text())
        return d if float(d.get("until", 0)) > time.time() else None
    except Exception:
        return None


def _run() -> None:
    import objc
    from AppKit import (NSApplication, NSApplicationActivationPolicyAccessory, NSBackingStoreBuffered, NSColor,
                        NSScreen, NSStatusWindowLevel, NSTimer, NSView, NSWindow, NSBezierPath,
                        NSWindowCollectionBehaviorCanJoinAllSpaces, NSWindowCollectionBehaviorStationary,
                        NSWindowStyleMaskBorderless)
    from Foundation import NSObject

    class EdgeView(NSView):
        def drawRect_(self, rect):                       # noqa: N802 (AppKit name)
            b = self.bounds()
            breath = getattr(self, "_alpha", 0.8)
            # three soft layers from wide and faint to a thin bright core, following the screen's corners
            for width, alpha in ((44.0, 0.10), (20.0, 0.22), (7.0, 0.85)):
                NSColor.colorWithRed_green_blue_alpha_(*ACCENT, alpha * breath).setStroke()
                inset = width / 2
                p = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                    ((inset, inset), (b.size.width - width, b.size.height - width)), 18, 18)
                p.setLineWidth_(width)
                p.stroke()
            ptr = _pointer()
            if ptr:                                          # a ring and its label at the spot Jarvis points to
                cx, cy = float(ptr["x"]), b.size.height - float(ptr["y"])   # top-left origin -> bottom-left
                for r, alpha, w in ((46.0, 0.35, 3.0), (30.0, 0.7, 3.0), (6.0, 1.0, 6.0)):
                    NSColor.colorWithRed_green_blue_alpha_(*ACCENT, alpha).setStroke()
                    ring = NSBezierPath.bezierPathWithOvalInRect_(((cx - r, cy - r), (2 * r, 2 * r)))
                    ring.setLineWidth_(w)
                    ring.stroke()
                if ptr.get("label"):
                    from AppKit import NSFont, NSFontAttributeName, NSForegroundColorAttributeName, NSString
                    attrs = {NSFontAttributeName: NSFont.systemFontOfSize_(15),
                             NSForegroundColorAttributeName: NSColor.whiteColor()}
                    NSString.stringWithString_(str(ptr["label"])[:60]).drawAtPoint_withAttributes_((cx + 54, cy - 9), attrs)

    class Ticker(NSObject):
        def initWithWindow_view_(self, w, v):          # noqa: N802
            self = objc.super(Ticker, self).init()
            self.w, self.v, self.shown, self.t0 = w, v, False, time.time()
            self.level, self.idle_since = 0.0, time.time()
            return self

        def tick_(self, _timer):                       # noqa: N802
            # Fade in over 0.35 s and out over 0.6 s, so the border never pops on or off.
            now = time.time()
            # The flag is a lease: it counts only while it was touched in the last few seconds. A flag left
            # behind by a crash or restart therefore fades out by itself instead of staying on.
            try:
                want = FLAG.exists() and now - FLAG.stat().st_mtime < LEASE_SECONDS
            except OSError:
                want = False
            want = want or _pointer() is not None          # a pointing ring is drawn on its own too
            step = 0.08 / (0.35 if want else 0.6)
            self.level = min(1.0, self.level + step) if want else max(0.0, self.level - step)
            if self.level > 0 and not self.shown:
                self.w.orderFrontRegardless()
                self.shown = True
            if self.shown:
                self.w.setAlphaValue_(self.level)
                self.v._alpha = 0.75 + 0.25 * (0.5 + 0.5 * math.sin((now - self.t0) * 2 * math.pi / 1.6))
                self.v.setNeedsDisplay_(True)
            if self.level <= 0 and self.shown:
                self.w.orderOut_(None)
                self.shown = False
            if want or FLAG.exists():
                self.idle_since = now
            elif now - self.idle_since > 3600:
                try:
                    PID.unlink(missing_ok=True)
                except OSError:
                    pass
                os._exit(0)                             # unused for an hour: let go of the process

    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)
    frame = NSScreen.mainScreen().frame()
    win = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(frame, NSWindowStyleMaskBorderless,
                                                                        NSBackingStoreBuffered, False)
    win.setOpaque_(False)
    win.setBackgroundColor_(NSColor.clearColor())
    win.setIgnoresMouseEvents_(True)
    win.setLevel_(NSStatusWindowLevel)
    win.setHasShadow_(False)
    win.setCollectionBehavior_(NWCB_ALL)
    view = EdgeView.alloc().initWithFrame_(frame)
    win.setContentView_(view)
    ticker = Ticker.alloc().initWithWindow_view_(win, view)
    NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(0.08, ticker, "tick:", None, True)
    PID.write_text(str(os.getpid()))
    app.run()


NWCB_ALL = 1 | (1 << 4)     # canJoinAllSpaces | stationary


if __name__ == "__main__":
    _run()
