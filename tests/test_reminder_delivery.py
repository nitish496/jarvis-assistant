"""A due reminder is shown as a Mac notification as well as spoken, and is not lost."""
import asyncio
import time

from jarvis import reminders


def test_notify_mac_runs_osascript_with_the_text(monkeypatch):
    calls = []

    class FakeProc:
        async def wait(self):
            return 0

    async def fake_exec(*args, **kw):
        calls.append(args)
        return FakeProc()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    ok = asyncio.run(reminders.notify_mac('Sir, a reminder: Call "family".'))
    assert ok and calls and calls[0][0] == "osascript"
    script = calls[0][2]
    assert "Jarvis reminder" in script and "Call 'family'." in script or "Call 'family'" in script


def test_due_reminder_is_notified_and_marked_done(monkeypatch):
    monkeypatch.setattr(reminders, "due", lambda now=None: [{"id": "r1", "title": "Call family", "at": time.time() - 1}])
    shown, marked = [], []

    async def fake_notify(line):
        shown.append(line)
        return True

    monkeypatch.setattr(reminders, "notify_mac", fake_notify)
    monkeypatch.setattr(reminders, "mark_done", lambda ids: marked.extend(ids))

    class Hub:
        busy = False
        state = "idle"
        quiet = True

        def __init__(self):
            self.said = []

        def activity(self, *a, **k): pass
        def say(self, *a, **k): pass
        def emit(self, type, **d): self.said.append(type)

    hub = Hub()
    assert asyncio.run(reminders.fire_due(hub)) == 1
    assert shown and "Call family" in shown[0]
    assert marked == ["r1"] and "announce" in hub.said


def test_busy_jarvis_keeps_the_reminder_due(monkeypatch):
    monkeypatch.setattr(reminders, "due", lambda now=None: [{"id": "r2", "title": "x", "at": 0}])
    marked = []
    monkeypatch.setattr(reminders, "mark_done", lambda ids: marked.extend(ids))

    class Hub:
        busy = True
        state = "thinking"
        quiet = False
    assert asyncio.run(reminders.fire_due(Hub())) == 0
    assert marked == []


def test_a_waiting_reminder_survives_a_long_run_of_daily_ones():
    import datetime as dt
    far = reminders.add("Renew the passport", dt.datetime.now() + dt.timedelta(days=200))
    daily = reminders.add("Drink water", dt.datetime.now() - dt.timedelta(seconds=5), repeat="day")
    for _ in range(reminders.KEEP + 20):                  # each day it is spoken and the next one is queued
        nxt = [x for x in reminders._load() if not x.get("done") and x["title"] == "Drink water"][0]
        reminders.mark_done([nxt["id"]])
    left = reminders._load()
    assert any(x["id"] == far["id"] and not x.get("done") for x in left)
    assert len(left) <= reminders.KEEP and daily["id"] not in {x["id"] for x in left}
