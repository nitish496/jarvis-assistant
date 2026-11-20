import asyncio
import datetime as dt

from jarvis import reminders, tasks
from jarvis.tools import day


def test_overdue_first_then_today_then_loose(tmp_path, monkeypatch):
    monkeypatch.setattr(reminders, "FILE", tmp_path / "r.json")
    now = dt.datetime(2026, 5, 10, 9, 0)
    monkeypatch.setattr(tasks, "list_tasks", lambda: [
        {"title": "Loose", "done": False},
        {"title": "Today thing", "due": "2026-05-10", "done": False},
        {"title": "Late B", "due": "2026-05-08", "done": False},
        {"title": "Late A", "due": "2026-05-02", "done": False},
        {"title": "Done", "due": "2026-05-10", "done": True},
        {"title": "Tomorrow", "due": "2026-05-11", "done": False}])
    reminders.add("Call home", dt.datetime(2026, 5, 10, 18, 0))
    out = day.pick(now)
    assert out[:3] == ["Late A (overdue)", "Late B (overdue)", "Today thing"]
    assert out[3] == "at 6:00 PM: Call home" and len(out) == 4


def test_clear_day(tmp_path, monkeypatch):
    monkeypatch.setattr(reminders, "FILE", tmp_path / "r.json")
    monkeypatch.setattr(tasks, "list_tasks", lambda: [])
    assert "clear" in asyncio.run(day.plan_my_day())
