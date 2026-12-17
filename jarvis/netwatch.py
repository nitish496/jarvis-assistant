"""Offline mode. Every few seconds: is the internet there? When it goes, Jarvis moves to the local model by itself
(speech and voice already run on this Mac) and says so; when it comes back, he returns to the cloud model.
Only a switch Jarvis made himself is undone: if you chose the local model, it stays."""
from __future__ import annotations

import asyncio
import socket

HOSTS = [("1.1.1.1", 443), ("generativelanguage.googleapis.com", 443)]
EVERY = 12.0                    # seconds between checks
READY_TIMEOUT = 5.0             # seconds to wait for the local model to say it is ready
GONE_AFTER = 2                  # failed checks in a row before we say it is gone (one dropped packet is not an outage)

online = True                   # last verdict (the notch and diagnostics read this)


def reachable(hosts=None, timeout: float = 2.5) -> bool:
    for host, port in (hosts or HOSTS):
        try:
            with socket.create_connection((host, port), timeout=timeout):
                return True
        except OSError:
            continue
    return False


class Watch:
    def __init__(self, hub, switch, ready, say=None, probe=reachable):
        """switch(mode, persist) -> (mode, label, line); ready() -> (ok, why); say(text) speaks a line."""
        self.hub, self.switch, self.ready, self.say, self.probe = hub, switch, ready, say, probe
        self.fails = 0
        self.auto = False           # True while the local model is in use because the internet went
        self.online = True

    def step(self, ok: bool | None = None, readiness: tuple[bool, str] | None = None) -> None:
        """One check and whatever follows from it. ok: the probe's answer, when it was taken elsewhere (the probe
        blocks, so run() takes it off the loop and calls this back on the loop: the dashboard events and the model
        switch must happen there, not on a worker thread). readiness: the local model's (ok, why), likewise asked
        elsewhere, for this step only."""
        global online
        ok = self.probe() if ok is None else ok
        self.fails = 0 if ok else self.fails + 1
        if not ok and self.fails < GONE_AFTER:
            return
        if ok == self.online:
            return
        self.online = online = ok
        self.hub.emit("net", online=ok)
        if not ok:
            self.hub.activity("No internet", "warn")
            if self.hub.provider == "cloud":
                good, why = self.ready() if readiness is None else readiness
                if good:
                    if readiness is None:
                        self.switch("local", False)
                    else:
                        self.switch("local", False, ready=readiness)     # not asked a second time
                    self.auto = True
                    self._say("No internet, sir. I am on the local model until it comes back.")
                else:
                    self._say("No internet, sir, and the local model is not ready: " + why)
        else:
            self.hub.activity("Internet is back", "info")
            from jarvis import settings
            if self.auto and settings.get("brain") == "local":
                self.auto = False               # he chose the local model meanwhile: stay on it
            if self.auto:
                self.switch("cloud", False)
                self.auto = False
                self._say("Internet is back, sir. Back on the cloud model.")

    def _say(self, text: str) -> None:
        try:
            self.hub.emit("transcript", role="jarvis", text=text, source="system", final=True)
            if self.say:
                self.say(text)
        except Exception:  # noqa: BLE001
            pass


async def run(hub, switch, ready, say) -> None:
    w = Watch(hub, switch, ready, say)
    loop = asyncio.get_running_loop()
    while True:
        try:
            ok = await loop.run_in_executor(None, w.probe)
            r = None
            if not ok and w.online and w.fails + 1 >= GONE_AFTER and w.hub.provider == "cloud":
                # Only when about to switch (not on every failed check of a long outage). Whether the local model is ready is a blocking call to Ollama (slow or hanging
                # exactly when things go wrong): asked here, off the loop, and handed to this one step().
                try:
                    r = await asyncio.wait_for(loop.run_in_executor(None, ready), READY_TIMEOUT)
                except asyncio.TimeoutError:
                    r = (False, "the local model did not answer")      # a hung Ollama must not hide the outage
                except Exception as e:  # noqa: BLE001 - the outage must still be recorded, with the local model "not ready"
                    r = (False, str(e))
            w.step(ok, r)
        except Exception:  # noqa: BLE001
            pass
        await asyncio.sleep(EVERY)
