"""Tests for the bugs found by the thirteenth code-review pass. Each was written to fail before its fix."""
import asyncio
import datetime as dt

import pytest

from jarvis import agents
from jarvis import brain as B
from jarvis.core import hub
from jarvis.tools import registry


class _Spoken:
    quiet = False

    def __init__(self):
        self.said = []

    async def _reply_short(self, text):
        self.said.append(text)


# 1. "quizzes" and "marksheet" still count
@pytest.mark.parametrize("subject", ["Quizzes for week 5", "Marksheet released"])
def test_quizzes_and_marksheet_count(subject):
    from jarvis.tools import mail
    assert mail.judge("A", "a@example.com", subject)[0] >= 2


# 2. a Gmail tab he went on to use (another view after "#") is not the same page
def test_gmail_view_after_hash_is_another_page():
    from jarvis import tabs
    assert not tabs._same_page("https://mail.google.com/mail/u/0/#inbox/FMfc?compose=new",
                               "https://mail.google.com/mail/u/0/#inbox")
    assert tabs._same_page("https://mail.google.com/mail/u/0/#inbox", "https://mail.google.com/mail/u/0/#inbox")
    assert tabs._same_page("https://example.com/a/", "https://example.com/a")


# 3. "finish the essay for monday" is due Monday, titled "finish the essay"
def test_trailing_for_date(monkeypatch):
    from jarvis import tasks

    class Wed(dt.date):
        @classmethod
        def today(cls):
            return cls(2026, 12, 16)
    monkeypatch.setattr(tasks, "date", Wed)
    assert tasks.split_due("finish the essay for monday") == ("finish the essay", "2026-12-21")
    assert tasks.split_due("study for sat") == ("study for sat", None)        # a short day name is a word


# 4. drafting never reopens Mail he has quit
def test_draft_does_not_reopen_mail(monkeypatch):
    from jarvis import prepared
    from jarvis.tools import mail
    monkeypatch.setattr(prepared, "RETRY_WAIT", 0)
    tries = []

    async def text(mid, limit=2500):
        tries.append(mid)
        return ""

    async def running(app):
        return False
    monkeypatch.setattr(mail, "message_text", text)
    monkeypatch.setattr(mail, "_running", running)
    monkeypatch.setattr(hub, "activity", lambda *a, **k: None)
    asyncio.run(prepared._draft_mail_reply({"id": "<a@example.com>", "sender": "Ana", "subject": "Hi"}))
    assert tries == []                    # (pass 15: not even the first read starts Mail)


# 5. a voice switch to local gives way to a switch made while Ollama was checked
def test_voice_local_switch_gives_way(monkeypatch):
    from jarvis import ollama_brain
    switched = []

    def ready(start=False):
        hub.provider_switches += 1                    # he clicked Cloud on the dashboard meanwhile
        return True, ""
    monkeypatch.setattr(ollama_brain, "ollama_ready", ready)
    monkeypatch.setattr(hub, "provider", "cloud")
    monkeypatch.setattr(hub, "set_provider", lambda mode, ready=None: switched.append(mode) or "ok")
    asyncio.run(B.Brain._fast_path(_Spoken(), "switch to the local model"))
    assert switched == []


# 6. opening the same address again keeps the first tab's landing address
def test_record_keeps_seen(tmp_path, monkeypatch):
    from jarvis import tabs
    monkeypatch.setattr(tabs, "FILE", tmp_path / "tabs.json")
    tabs._save([{"url": "https://mail.google.com/mail/", "at": 0, "seen": "https://mail.google.com/mail/u/0/#inbox",
                 "tabs": [{"app": "Google Chrome", "tabid": 4}]}])
    tabs.record("https://mail.google.com/mail/")
    assert tabs._load()[0].get("seen") == "https://mail.google.com/mail/u/0/#inbox"


# 7. the address search tells upper and lower case apart
def test_address_search_considers_case(tmp_path, monkeypatch):
    from jarvis import tabs
    monkeypatch.setattr(tabs, "FILE", tmp_path / "tabs.json")
    tabs._save([{"url": "https://www.youtube.com/watch?v=AbCdEf", "at": 0}])
    scripts = []

    async def sh(cmd, timeout=None):
        return (0, "") if cmd[-1] == "Safari" else (1, "")

    async def osa(script, timeout=None):
        scripts.append(script)
        return 0, "0"
    monkeypatch.setattr(registry, "sh", sh)
    monkeypatch.setattr(registry, "osa", osa)
    asyncio.run(tabs.close_recorded(0.0))
    assert any("considering case" in s for s in scripts)


# 8. the look before an open waits at most a second per call
# Changed in pass 19: two seconds (a cold browser often needs more than one), the browsers asked at the same time
def test_snapshot_waits_at_most_a_second(monkeypatch, tmp_path):
    from jarvis import tabs
    monkeypatch.setattr(tabs, "FILE", tmp_path / "tabs.json")
    waits = []

    async def osa(script, timeout=None):
        waits.append(timeout)
        return 0, "Safari" if "frontmost" in script else "1|1|https://x.example/|7"

    async def sh(cmd, timeout=None):
        return 0, ""
    monkeypatch.setattr(registry, "osa", osa)
    monkeypatch.setattr(registry, "sh", sh)
    asyncio.run(tabs.open_page("https://example.com/a"))
    assert waits and max(waits) <= 2


# 9. "cities" and "city" match; "buses" and "bus"
def test_more_plurals():
    from jarvis import memory
    for a, b in (("cities", "city"), ("buses", "bus"), ("movies", "movie"), ("days", "day"), ("exams", "exam")):
        assert memory._stem(a) == memory._stem(b)


# 10. the set of approvals answered by voice stays small
def test_voice_answered_is_capped():
    B._VOICE_ANSWERED.clear()
    for i in range(1000):
        B._remember_voice_answer(f"a{i}")
    assert len(B._VOICE_ANSWERED) <= 500 and "a999" in B._VOICE_ANSWERED


# 11. an away reply to mail is written from the mail itself
def test_away_mail_draft_reads_the_body(monkeypatch):
    from jarvis import away
    from jarvis.tools import mail
    prompts = []

    async def text(mid, limit=2500):
        return "Can we meet Thursday?"

    async def running(app):
        return True
    monkeypatch.setattr(mail, "message_text", text)
    monkeypatch.setattr(mail, "_running", running)

    class Resp:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def json(self):
            return {"response": "Sure."}

    class Session:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def post(self, url, json=None):
            prompts.append(json["prompt"])
            return Resp()
    import aiohttp
    monkeypatch.setattr(aiohttp, "ClientSession", Session)
    asyncio.run(away.write_draft({"source": "mail", "who": "Prof", "texts": ["Re: project"], "id": "<p@example.com>"}))
    assert prompts and "Thursday" in prompts[0]


# 12. "cancel" to a job's question ends the conversation turn
def test_job_cancel_ends_the_turn(monkeypatch):
    from jarvis.voice.controller import VoiceController
    monkeypatch.setattr(B, "_job_just_asked", lambda **k: True)
    vc = object.__new__(VoiceController)

    class Speaker:
        def stop(self):
            pass

    class Hub:
        has_pending_permission = False
        loop = None

        def submit_threadsafe(self, text, source):
            pass
    vc.hub, vc.speaker, vc.events, vc.on_decision = Hub(), Speaker(), [], None
    vc._clock, vc.stats, vc._convo_turn = 0.0, {"submitted": 0}, True
    vc._act("cancel", via="voice")
    assert vc._convo_turn is False


# 13. Changed in pass 14: any announcement after a job's question ends it (see test_review_pass14), whatever it says
def test_approve_in_an_announcement_does_not_block(monkeypatch):
    monkeypatch.setattr(hub, "transcript", [
        {"role": "jarvis", "text": agents.ASK_LINE},
        {"role": "jarvis", "text": "Sir, a job is finished: approve the PR descriptions."},
        {"role": "user", "text": "yes"}])
    assert B._job_just_asked() is False
    monkeypatch.setattr(hub, "transcript", [
        {"role": "jarvis", "text": agents.ASK_LINE},
        {"role": "jarvis", "text": "Sir, I have a draft reply to Ana ready for your approval."},
        {"role": "user", "text": "yes"}])
    assert B._job_just_asked() is False
