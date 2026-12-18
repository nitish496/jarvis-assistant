"""Menu bar icon (rumps). Runs on the MAIN thread; hub events arrive on the asyncio thread,
so the title is refreshed by a rumps.Timer that polls hub.state."""
from __future__ import annotations

import logging

import rumps

from jarvis.core import hub

log = logging.getLogger("jarvis.menubar")

GLYPHS = {
    "idle": "◉ J",
    "listening": "● J",
    "thinking": "◌ J",
    "speaking": "♪ J",
    "waiting_permission": "? J",
}
PAUSED = "⏸ J"


def title_for(state: str, paused: bool) -> str:
    if paused:
        return PAUSED
    return GLYPHS.get(state, GLYPHS["idle"])


class JarvisMenu(rumps.App):
    def __init__(self, app) -> None:
        super().__init__("Jarvis", title=GLYPHS["idle"], quit_button=None)
        self.jarvis = app
        self.status_item = rumps.MenuItem("Status: idle")
        self.pause_item = rumps.MenuItem("Pause Listening", callback=self.toggle_pause)
        self.menu = [
            self.status_item,
            None,
            rumps.MenuItem("Open Dashboard", callback=self.open_dashboard),
            self.pause_item,
            rumps.MenuItem("Stop All", callback=self.stop_all),
            rumps.MenuItem("Resume Background Work", callback=self.resume_jobs),
            None,
            rumps.MenuItem("Check Permissions…", callback=self.check_permissions),
            None,
            rumps.MenuItem("Quit Jarvis", callback=self.quit),
        ]
        self._timer = rumps.Timer(self._tick, 0.4)
        self._timer.start()
        self._last = None

    def _tick(self, _sender) -> None:
        state, paused = hub.state, hub.listening_paused
        key = (state, paused)
        if key == self._last:
            return
        self._last = key
        self.title = title_for(state, paused)
        self.status_item.title = "Status: paused" if paused else f"Status: {state.replace('_', ' ')}"
        self.pause_item.title = "Resume Listening" if paused else "Pause Listening"

    def open_dashboard(self, _=None) -> None:
        self.jarvis.open_window()

    def toggle_pause(self, _=None) -> None:
        if hub.loop:
            hub.loop.call_soon_threadsafe(hub.set_listening_paused, not hub.listening_paused)

    def stop_all(self, _=None) -> None:
        hub.interrupt_threadsafe()
        if hub.loop:                                   # "Stop All" also ends the background jobs
            from jarvis import agents
            hub.loop.call_soon_threadsafe(agents.stop_all_and_say)

    def resume_jobs(self, _=None) -> None:
        """Turn off the job kill switch that Stop All turned on (the same as saying "resume everything")."""
        from jarvis import agents, jobs
        jobs.resume_all()                              # at once (the switch is a plain flag), and said aloud
        if hub.loop:
            hub.loop.call_soon_threadsafe(agents.resume_all_and_say)

    def check_permissions(self, _=None) -> None:
        from jarvis import permcheck
        res = permcheck.check_all()
        bad = [r for r in res if r["status"] == "missing"]
        unk = [r for r in res if r["status"] == "unknown"]
        if not bad:
            msg = "All checked permissions are granted."
            if unk:
                msg += "\n\nUnknown until first use: " + ", ".join(r["name"] for r in unk)
            rumps.alert("Jarvis permissions", msg)
            return
        text = "\n\n".join(f"{r['name']}\n{r['fix']}" for r in bad)
        if rumps.alert("Jarvis permissions", text, ok="Open Settings", cancel="Close") == 1:
            permcheck.open_settings(bad[0]["name"])

    def quit(self, _=None) -> None:
        self.jarvis.request_stop()
        rumps.quit_application()


def run_menubar(app) -> None:
    JarvisMenu(app).run()
