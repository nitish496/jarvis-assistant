"""Tests for the bugs found by the eleventh code-review pass. Each was written to fail before its fix."""
import asyncio
import datetime as dt

import pytest

from jarvis import agents, jobs
from jarvis import brain as B
from jarvis.core import hub
from jarvis.tools import registry


class _Spoken:
    quiet = False

    def __init__(self):
        self.said = []

    async def _reply_short(self, text):
        self.said.append(text)


# 1. a reply whose mail is gone is not sent to another mail with the same sender and subject
def test_reply_to_a_gone_mail_is_not_sent_elsewhere(monkeypatch):
    from jarvis.tools import mail
    from jarvis.tools.registry import ToolError
    scripts = []

    async def osa(script, timeout=None):
        scripts.append(script)
        return (0, "NONE") if "message id is" in script else (0, "Project" + mail.MARK + "Bob")
    monkeypatch.setattr(registry, "osa", osa)
    with pytest.raises(ToolError):
        asyncio.run(mail.send_reply("Bob", "Project", "thanks", message_id="<a@example.com>"))
    assert not any("sender contains" in s for s in scripts)


# 2. "finish lab by friday" said on a Friday is due today, as parse_due("by friday") is
def test_split_due_keeps_the_by(monkeypatch):
    from jarvis import tasks

    class Friday(dt.date):
        @classmethod
        def today(cls):
            return cls(2026, 12, 18)
    monkeypatch.setattr(tasks, "date", Friday)
    assert tasks.split_due("finish lab by friday") == ("finish lab", "2026-12-18")
    assert tasks.split_due("finish lab friday") == ("finish lab", "2026-12-25")


# 3. "urgently", "importantly", "interviewing" still count
@pytest.mark.parametrize("subject", ["Please respond urgently", "Importantly, read this", "Interviewing next week"])
def test_inflected_urgent_words_count(subject):
    from jarvis.tools import mail
    assert mail.judge("A", "a@example.com", subject)[0] >= 2


# 4. a Safari tab found by its position is closed only when it shows the very address Jarvis opened
def test_safari_position_does_not_close_a_landing_page_of_his(tmp_path, monkeypatch):
    from jarvis import tabs
    monkeypatch.setattr(tabs, "FILE", tmp_path / "tabs.json")
    tabs._save([{"url": "https://mail.google.com/mail/", "seen": "https://mail.google.com/mail/u/0/#inbox", "at": 0,
                 "tabs": [{"app": "Safari", "win": 7, "tab": 5}]}])
    closed = []

    async def sh(cmd, timeout=None):
        return (0, "") if cmd[-1] == "Safari" else (1, "")

    async def osa(script, timeout=None):
        if "return URL of tab 5 of window id 7" in script:
            return 0, "https://mail.google.com/mail/u/0/#inbox"           # his own inbox moved into place 5
        if "close tab 5 of window id 7" in script:
            closed.append(1)
        return 0, "0"
    monkeypatch.setattr(registry, "sh", sh)
    monkeypatch.setattr(registry, "osa", osa)
    asyncio.run(tabs.close_recorded(0.0))
    assert closed == []


# 5. a job stopped just as its time ran out is a stop, not "ran out of time"
def test_stop_during_budget_cancel_is_a_stop(monkeypatch):
    monkeypatch.setattr(jobs, "get_job", lambda jid: {"id": jid})
    monkeypatch.setattr(jobs, "active_seconds", lambda j: 999)

    async def work():
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            await asyncio.sleep(0.3)                  # it takes a moment to wind down
            raise

    async def go():
        t = asyncio.ensure_future(agents._within_budget("j", 1, work()))
        await asyncio.sleep(1.1)                      # the budget check has cancelled the work and waits for it
        t.cancel()                                    # he says "stop everything" right then
        try:
            await t
        except asyncio.CancelledError:
            return "stopped"
        except asyncio.TimeoutError:
            return "timeout"
    assert asyncio.run(go()) == "stopped"


# 6. "cancel" or "never mind" after a job's question refuses the step (and stops)
@pytest.mark.parametrize("text", ["cancel", "never mind"])
def test_cancel_after_a_job_question_refuses(monkeypatch, text):
    monkeypatch.setattr(hub, "transcript", [{"role": "jarvis", "text": agents.ASK_LINE}, {"role": "user", "text": text}])
    j = jobs.create("job C11")
    jobs.request_approval(j["id"], "send_mail", {}, "C")
    stops = []
    monkeypatch.setattr(hub, "interrupt", lambda *a, **k: stops.append(1))
    asyncio.run(B.Brain._fast_path(_Spoken(), text))
    assert jobs.get_job(j["id"])["approvals"][0]["state"] == "refused" and stops


# 7. the look at the browser before an open is quick
def test_snapshot_before_open_is_quick(monkeypatch, tmp_path):
    from jarvis import tabs
    monkeypatch.setattr(tabs, "FILE", tmp_path / "tabs.json")
    waits = []

    async def osa(script, timeout=None):
        waits.append(timeout)
        return 0, "Dashboard"

    async def sh(cmd, timeout=None):
        return 0, ""
    monkeypatch.setattr(registry, "osa", osa)
    monkeypatch.setattr(registry, "sh", sh)
    asyncio.run(tabs.open_page("https://example.com/a"))
    assert waits and max(waits) <= 2


# 8. recall does not fold different words together
@pytest.mark.parametrize("word,stem", [("news", "news"), ("physics", "physics"), ("this", "this"),
                                       ("exams", "exam"), ("bikes", "bike")])
def test_stem_only_folds_plurals(word, stem):
    from jarvis import memory
    assert memory._stem(word) == stem
