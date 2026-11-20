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


def test_mail_count_is_kept_for_notch(monkeypatch):
    import asyncio
    from jarvis import mailwatch

    class Hub:
        busy = False
        state = "idle"
        def activity(self, *a, **k): pass
        def say(self, *a, **k): pass
        def emit(self, *a, **k): pass

    monkeypatch.setattr(mailwatch, "_load", lambda: [])          # already seen: count, but say nothing new
    monkeypatch.setattr(mailwatch, "_save", lambda ids: None)
    rows = [{"id": "1", "score": 3, "sender": "a", "subject": "x"}, {"id": "2", "score": 1, "sender": "b", "subject": "y"}]
    asyncio.run(mailwatch.check(hub=Hub(), rows=rows))
    assert mailwatch.needing == 1                                # only score >= 2 counts


def test_notch_shows_focus_word_and_server_sends_it():
    from pathlib import Path
    root = Path(__file__).parent.parent / "jarvis"
    js = (root / "web" / "notch.js").read_text(encoding="utf-8")
    assert "focusOn = !!ev.focus" in js and 'return "FOCUS"' in js
    assert '"focus":' in (root / "server.py").read_text(encoding="utf-8")


def test_notch_has_an_equalizer_strip_fed_by_level_events():
    from pathlib import Path
    web = Path(__file__).parent.parent / "jarvis" / "web"
    html = (web / "notch.html").read_text(encoding="utf-8")
    js = (web / "notch.js").read_text(encoding="utf-8")
    assert 'id="eq"' in html
    assert "eqPush(ev.v)" in js and "window.notchLevel" in js and "eqRun(open)" in js
