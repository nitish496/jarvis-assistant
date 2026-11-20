import asyncio
import datetime as dt

import pytest

from jarvis import reminders
from jarvis.tools import exams


def test_exam_makes_two_reminders(tmp_path, monkeypatch):
    monkeypatch.setattr(reminders, "FILE", tmp_path / "r.json")
    day = dt.date.today() + dt.timedelta(days=10)
    out = asyncio.run(exams.add_exam("Maths", day.isoformat()))
    assert "Maths exam" in out
    titles = [x["title"] for x in reminders._load()]
    assert any("three days" in t for t in titles) and any("today" in t for t in titles)


def test_past_date_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(reminders, "FILE", tmp_path / "r.json")
    with pytest.raises(Exception):
        asyncio.run(exams.add_exam("Maths", (dt.date.today() - dt.timedelta(days=2)).isoformat()))


def test_persona_file_is_read_into_the_prompt():
    from jarvis import brain
    assert "sir" in brain.persona_text()
    assert brain.system_prompt().startswith("YOUR PERSONALITY")


def test_far_exam_gets_week_and_eve_reminders(tmp_path, monkeypatch):
    monkeypatch.setattr(reminders, "FILE", tmp_path / "r.json")
    day = dt.date.today() + dt.timedelta(days=12)
    asyncio.run(exams.add_exam("Physics", day.isoformat()))
    titles = [x["title"] for x in reminders._load()]
    assert any("a week away" in t for t in titles) and any("tomorrow" in t for t in titles)
    assert len(titles) == 4


def test_near_exam_skips_week_reminder(tmp_path, monkeypatch):
    monkeypatch.setattr(reminders, "FILE", tmp_path / "r.json")
    day = dt.date.today() + dt.timedelta(days=4)
    asyncio.run(exams.add_exam("Chem", day.isoformat()))
    titles = [x["title"] for x in reminders._load()]
    assert not any("a week away" in t for t in titles) and any("tomorrow" in t for t in titles)


def test_plan_titles_spread_topics_and_end_with_past_paper():
    t = exams.plan_titles("Maths", ["algebra", "calculus", "vectors", "stats"], 5)
    assert len(t) == 5 and "algebra" in t[0] and "stats" in t[3] and "past paper" in t[4]
    assert exams.plan_titles("Maths", [], 1) == ["Revise Maths: everything, then one past paper"]
    assert len(exams.plan_titles("Maths", [], 30)) == 7


def test_study_plan_adds_dated_tasks_once(tmp_path, monkeypatch):
    from jarvis import tasks
    store = []
    monkeypatch.setattr(tasks, "list_tasks", lambda: list(store))
    monkeypatch.setattr(tasks, "add_task", lambda title, due=None: store.append({"title": title, "due": due, "done": False}) or store[-1])
    day = dt.date.today() + dt.timedelta(days=4)
    out = asyncio.run(exams.study_plan("Physics", day.isoformat(), "optics, waves"))
    assert "4 revision tasks" in out and len(store) == 4
    assert store[-1]["due"] == (day - dt.timedelta(days=1)).isoformat() and store[0]["due"] == (day - dt.timedelta(days=4)).isoformat()
    assert "0 revision tasks" in asyncio.run(exams.study_plan("Physics", day.isoformat(), "optics, waves"))
    with pytest.raises(Exception):
        asyncio.run(exams.study_plan("Physics", dt.date.today().isoformat()))
