import datetime as dt

import pytest

from jarvis import reminders, tasks, winddown


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(reminders, "FILE", tmp_path / "r.json")
    monkeypatch.setattr(tasks, "list_tasks", lambda: [{"title": "Lab report", "due": "2026-05-02", "done": False}])


NIGHT = dt.datetime(2026, 5, 1, 22, 40)


def test_says_one_line_when_something_waits_tomorrow():
    reminders.add("Call home", dt.datetime(2026, 5, 2, 9, 0))
    out = winddown.line(NIGHT)
    assert "2 things waiting tomorrow, the first at 9:00 AM" in out and "good night" in out


def test_task_only_has_no_time():
    out = winddown.line(NIGHT)
    assert "1 thing waiting tomorrow." in out


def test_only_inside_the_window_and_once_a_day():
    assert winddown.line(dt.datetime(2026, 5, 1, 21, 0)) is None
    assert winddown.line(dt.datetime(2026, 5, 1, 23, 5)) is None
    assert winddown.line(NIGHT, shown_day="2026-05-01") is None
    assert winddown.line(NIGHT, shown_day="2026-04-30") is not None


def test_silent_when_tomorrow_is_clear(monkeypatch):
    monkeypatch.setattr(tasks, "list_tasks", lambda: [])
    assert winddown.line(NIGHT) is None
