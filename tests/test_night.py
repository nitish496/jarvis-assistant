import datetime as dt

from jarvis import reminders, tasks
from jarvis.tools import night


def test_clear_night(tmp_path, monkeypatch):
    monkeypatch.setattr(reminders, "FILE", tmp_path / "r.json")
    monkeypatch.setattr(tasks, "list_tasks", lambda: [])
    assert "clear" in night.build(dt.datetime(2026, 5, 1, 22, 0))


def test_lists_tomorrow_only(tmp_path, monkeypatch):
    monkeypatch.setattr(reminders, "FILE", tmp_path / "r.json")
    now = dt.datetime(2026, 5, 1, 22, 0)
    reminders.add("Call home", dt.datetime(2026, 5, 2, 9, 0))
    reminders.add("Next week thing", dt.datetime(2026, 5, 9, 9, 0))
    monkeypatch.setattr(tasks, "list_tasks", lambda: [
        {"title": "Lab report", "due": "2026-05-02", "done": False},
        {"title": "Old", "due": "2026-04-20", "done": False},
        {"title": "Done", "due": "2026-05-02", "done": True}])
    out = night.build(now)
    assert "Call home" in out and "Next week" not in out
    assert "Lab report" in out and "1 overdue task " in out and "Done" not in out
