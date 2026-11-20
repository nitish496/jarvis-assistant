"""Autopilot: urgent mail gets one reminder, at a sensible hour, never twice, never a flood."""
import datetime as dt

from jarvis import autopilot, reminders


def _iso(monkeypatch, tmp_path):
    monkeypatch.setattr(reminders, "FILE", tmp_path / "r.json")


def row(subject="Fee payment due", score=5, sender="Registrar"):
    return {"sender": sender, "subject": subject, "score": score}


def test_hours(monkeypatch):
    assert autopilot.when_for(dt.datetime(2026, 11, 20, 10, 0)).hour == 13
    assert autopilot.when_for(dt.datetime(2026, 11, 20, 20, 30)) == dt.datetime(2026, 11, 21, 8, 30)   # would land at 23:30
    assert autopilot.when_for(dt.datetime(2026, 11, 20, 2, 0)) == dt.datetime(2026, 11, 20, 8, 30)    # would land at 05:00


def test_only_urgent_gets_reminder(monkeypatch, tmp_path):
    _iso(monkeypatch, tmp_path)
    made = autopilot.follow_up([row(score=2), row("Exam notice", 6)])
    assert len(made) == 1 and "Exam notice" in made[0]["title"]


def test_not_twice(monkeypatch, tmp_path):
    _iso(monkeypatch, tmp_path)
    assert len(autopilot.follow_up([row()])) == 1
    assert autopilot.follow_up([row()]) == []
    assert len([x for x in reminders._load()]) == 1


def test_done_reminder_can_come_again(monkeypatch, tmp_path):
    _iso(monkeypatch, tmp_path)
    made = autopilot.follow_up([row()])
    reminders.mark_done([made[0]["id"]])
    assert len(autopilot.follow_up([row()])) == 1


def test_never_floods(monkeypatch, tmp_path):
    _iso(monkeypatch, tmp_path)
    made = autopilot.follow_up([row(f"S{i}") for i in range(6)])
    assert len(made) == 2


def test_spoken_line():
    assert autopilot.line_for([]) == ""
    t = dt.datetime(2026, 11, 20, 13, 0).timestamp()
    assert "1:00 pm" in autopilot.line_for([{"at": t}])
    assert "2 reminders" in autopilot.line_for([{"at": t}, {"at": t}])


def test_mailwatch_announces_and_sets_reminder(monkeypatch, tmp_path):
    import asyncio
    from jarvis import mailwatch
    from jarvis.core import Hub
    _iso(monkeypatch, tmp_path)
    monkeypatch.setattr(mailwatch, "SEEN", tmp_path / "seen.json")
    mailwatch._save(["old"])
    hub = Hub(); said = []
    hub.say = lambda who, text: said.append(text)
    rows = [{"id": "m1", "sender": "Registrar", "address": "r@uni.edu", "subject": "Fee deadline tomorrow", "score": 5, "uni": True}]
    new = asyncio.run(mailwatch.check(hub, rows=rows))
    assert new and "reminder" in said[0] and len(reminders._load()) == 1


def test_quiet_hours():
    import datetime as dt
    from jarvis import autopilot
    q = lambda h: autopilot.quiet_now(dt.datetime(2026, 1, 1, h, 0))
    assert q(23) and q(2) and q(6) and not q(7) and not q(12) and not q(22)


def test_live_check_is_silent_at_night(monkeypatch):
    import asyncio
    from jarvis import autopilot, mailwatch, power
    monkeypatch.setattr(power, "away", lambda *_: False)
    monkeypatch.setattr(autopilot, "quiet_now", lambda *a: True)
    assert asyncio.run(mailwatch.check(None)) == []


def test_focus_holds_news_then_ends():
    import time
    from jarvis import autopilot
    autopilot.focus(30)
    try:
        assert autopilot.focusing() and autopilot.quiet_now()
        assert not autopilot.focusing(time.time() + 31 * 60)
    finally:
        autopilot.focus(0)
    assert not autopilot.focusing()


def test_focus_tool():
    import asyncio
    from jarvis import autopilot
    from jarvis.tools import night
    try:
        assert "Focus on for 45" in asyncio.run(night.focus(45)) and autopilot.focusing()
        assert "off" in asyncio.run(night.focus(0)) and not autopilot.focusing()
    finally:
        autopilot.focus(0)


def test_about_mentions_new_features_and_focus():
    import asyncio
    from jarvis import autopilot
    from jarvis.tools import about
    try:
        autopilot.focus(10)
        out = asyncio.run(about._about())
        assert "Focus mode is on" in out and "Telugu" in out and "good night" in out
    finally:
        autopilot.focus(0)
