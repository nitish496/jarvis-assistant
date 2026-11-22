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
ACCENT = (0.25, 0.75, 1.0)
LEASE_SECONDS = 3.0      # the flag must be refreshed this often to stay visible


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
            a = getattr(self, "_alpha", 0.8)

            for width, alpha in ((40.0, 0.12), (18.0, 0.28), (6.0, 1.0)):
                NSColor.colorWithRed_green_blue_alpha_(*ACCENT, alpha * a).setStroke()
                p = NSBezierPath.bezierPathWithRect_(((width / 2, width / 2), (b.size.width - width, b.size.height - width)))
                p.setLineWidth_(width)
                p.stroke()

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
            if want:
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
