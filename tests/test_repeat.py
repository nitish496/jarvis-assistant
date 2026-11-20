import asyncio
import datetime as dt
import time

import pytest

from jarvis import reminders
from jarvis.tools import night


@pytest.fixture(autouse=True)
def _file(tmp_path, monkeypatch):
    monkeypatch.setattr(reminders, "FILE", tmp_path / "r.json")


def test_repeating_reminder_comes_back_after_speaking():
    r = reminders.add("Take vitamins", dt.datetime.now() - dt.timedelta(minutes=1), repeat="day")
    reminders.mark_done([r["id"]])
    items = reminders._load()
    assert len(items) == 2
    nxt = [x for x in items if not x["done"]][0]
    assert nxt["repeat"] == "day" and nxt["at"] > time.time() and nxt["title"] == "Take vitamins"


def test_long_sleep_skips_missed_days_not_floods():
    old = time.time() - 5 * 86400
    assert reminders.next_time(old, "day") > time.time()
    assert reminders.next_time(old, "week") - old == 7 * 86400


def test_plain_reminder_does_not_repeat():
    r = reminders.add("once", dt.datetime.now() - dt.timedelta(minutes=1))
    reminders.mark_done([r["id"]])
    assert len(reminders._load()) == 1


def test_repeat_tool_and_bad_time():
    out = asyncio.run(night.repeat_reminder("Stretch", "07:30", "every week"))
    assert "every week at 07:30" in out and reminders._load()[0]["repeat"] == "week"
    with pytest.raises(Exception):
        asyncio.run(night.repeat_reminder("x", "late"))


def test_snooze_brings_last_spoken_back():
    with pytest.raises(Exception):
        asyncio.run(night.snooze(5))
    r = reminders.add("Call home", dt.datetime.now() - dt.timedelta(minutes=1))
    reminders.mark_done([r["id"]])
    assert "Snoozed for 5 minutes: Call home" in asyncio.run(night.snooze(5))
    waiting = [x for x in reminders._load() if not x["done"]]
    assert len(waiting) == 1 and 4 * 60 < waiting[0]["at"] - time.time() <= 5 * 60


def test_reminder_is_said_in_the_script_it_was_written_in():
    assert reminders.spoken_line("Call home") == "Sir, a reminder: Call home."
    assert reminders.spoken_line("అమ్మకి ఫోన్ చేయి") == "సర్, రిమైండర్: అమ్మకి ఫోన్ చేయి."
    assert reminders.spoken_line("माँ को फोन करो") == "सर, रिमाइंडर: माँ को फोन करो।"


def test_cancel_reminder_by_words():
    reminders.add("Deal with mail from Dean: fee deadline", dt.datetime.now() + dt.timedelta(hours=3))
    reminders.add("Call home", dt.datetime.now() + dt.timedelta(hours=1))
    assert reminders.cancel("") == []                     # must say which one
    assert reminders.cancel("nothing like this") == []
    out = asyncio.run(night.cancel_reminder("mail dean"))
    assert "Cancelled: Deal with mail from Dean" in out
    assert [x["title"] for x in reminders._load()] == ["Call home"]
    with pytest.raises(Exception):
        asyncio.run(night.cancel_reminder("mail dean"))


def test_cancel_never_touches_spoken_or_other_reminders():
    r = reminders.add("Call home", dt.datetime.now() - dt.timedelta(minutes=1))
    reminders.mark_done([r["id"]])
    assert reminders.cancel("call home") == []
