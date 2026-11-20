"""Low battery: said once at 20% and once at 10% while unplugged, never at night, and it rearms when plugged in.
Nothing is changed on the Mac; he is only told, in one short line."""
from __future__ import annotations

import asyncio

STEPS = (20, 10)             # percent levels that each get one warning
REARM = 30                   # above this (or charging) the warnings arm again


class Watch:
    def __init__(self) -> None:
        self.said: set[int] = set()

    def step(self, pct, charging: bool, quiet: bool = False) -> str | None:
        """The line to say now, or None."""
        if pct is None:
            return None
        if charging or pct > REARM:
            self.said.clear()
            return None
        if quiet:
            return None
        for lvl in sorted(STEPS):                 # lowest level first: at 8% say the 10 line, not the 20 line
            if pct <= lvl and lvl not in self.said:
                self.said |= {s for s in STEPS if s >= lvl}
                return (f"Battery is at {round(pct)} percent, sir. Plug in soon." if lvl == 20
                        else f"Battery is at {round(pct)} percent, sir. Plug in now, I will not last long.")
        return None


def read():
    import psutil
    b = psutil.sensors_battery()
    return (b.percent, bool(b.power_plugged)) if b else (None, True)


async def run(hub, speak, every: float = 60.0) -> None:
    from jarvis import autopilot
    w = Watch()
    while True:
        try:
            pct, chg = read()
            line = w.step(pct, chg, autopilot.quiet_now())
            if line:
                hub.activity(line, "warn")
                speak(line)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            print(f"[battery] watch error: {e!r}")
        await asyncio.sleep(every)
