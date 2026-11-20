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
