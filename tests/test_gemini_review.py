"""Fixes from the Gemini review: each test pins one bug that used to slip through."""
import datetime as dt

from jarvis import config, instant, tasks
from jarvis.tools import exams


def test_wifi_with_a_hyphen_is_routed():
    for text in ("is wi-fi on", "turn on wi-fi", "turn off wi-fi", "wi-fi off"):
        r = instant.route(text)
        assert r is not None and r.kind == "wifi", text


def test_sums_with_signs_are_answered():
    assert instant.route("what is 5 + 3").answer == "5 + 3 is 8."
    assert instant.route("what is 7-2").answer == "7 - 2 is 5."
    assert instant.route("what is 9 / 3").answer == "9 / 3 is 3."


def test_capitalised_short_day_names_give_a_date():
    title, due = tasks.split_due("finish lab by Tues")
    assert title == "finish lab" and due is not None
    title, due = tasks.split_due("report due Thurs")
    assert title == "report" and due is not None


def test_backup_key_alone_counts_and_blank_key_does_not(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY_2", "k2")
    assert config.has_key("gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "   ")
    monkeypatch.delenv("GEMINI_API_KEY_2", raising=False)
    assert not config.has_key("gemini")


def test_exam_reminder_already_past_today_is_not_made(tmp_path, monkeypatch):
    import asyncio
    from jarvis import reminders
    monkeypatch.setattr(reminders, "FILE", tmp_path / "r.json")
    late = dt.datetime.combine(dt.date.today(), dt.time(21, 0))

    class Clock(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return late
    monkeypatch.setattr(exams.dt, "datetime", Clock)
    tomorrow = dt.date.today() + dt.timedelta(days=1)
    asyncio.run(exams.add_exam("Maths", tomorrow.isoformat()))
    titles = [x["title"] for x in reminders._load()]
    assert not any("tomorrow" in t for t in titles)          # 20:00 today has gone: no evening-before reminder
    assert any("Good luck" in t for t in titles)              # the morning of the exam is still ahead
