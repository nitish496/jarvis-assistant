import datetime as dt
import time

from jarvis import reminders


def test_next_pending_picks_soonest(tmp_path, monkeypatch):
    monkeypatch.setattr(reminders, "FILE", tmp_path / "r.json")
    now = time.time()
    reminders.add("later thing", dt.datetime.fromtimestamp(now + 3600))
    reminders.add("soon thing", dt.datetime.fromtimestamp(now + 600))
    nxt = reminders.next_pending()
    assert nxt["title"] == "soon thing"
    assert 9 <= nxt["minutes"] <= 10


def test_next_pending_none_when_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(reminders, "FILE", tmp_path / "r.json")
    assert reminders.next_pending() is None
