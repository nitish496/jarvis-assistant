"""Tests for the bugs found by the sixteenth code-review pass. Each was written to fail before its fix."""
import asyncio

import pytest

from jarvis import agents, jobs
from jarvis import brain as B
from jarvis.core import hub
from jarvis.tools import registry


# 1. a spoken "cancel" to a second job's question is checked with the reply not yet in the transcript
def test_job_question_check_for_a_reply_not_yet_said(monkeypatch):
    monkeypatch.setattr(hub, "transcript", [{"role": "jarvis", "text": agents.ASK_LINE},
                                            {"role": "user", "text": "yes"},
                                            {"role": "jarvis", "text": B._JOB_ALLOWED},
                                            {"role": "jarvis", "text": agents.ASK_LINE}])
    assert B._job_just_asked(reply_pending=True) is True
    assert B._job_just_asked() is False              # (a reply already said, followed by a question: not its answer)


# 2. "yeah go on", "yes I said yes" are yeses
@pytest.mark.parametrize("text", ["yeah go on", "yes I said yes", "go on"])
def test_more_spoken_yeses(text):
    from jarvis.core import answer_of
    assert answer_of(text) is True


# 3. a home page Jarvis opened in Safari is never closed by its position
def test_safari_home_page_not_closed_by_position(tmp_path, monkeypatch):
    from jarvis import tabs
    monkeypatch.setattr(tabs, "FILE", tmp_path / "tabs.json")
    tabs._save([{"url": "https://youtube.com/", "at": 0, "tabs": [{"app": "Safari", "win": 77, "tab": 3}]}])
    closed = []

    async def sh(cmd, timeout=None):
        return (0, "") if cmd[-1] == "Safari" else (1, "")

    async def osa(script, timeout=None):
        if "return URL of tab 3 of window id 77" in script:
            return 0, "https://www.youtube.com/"
        if "close tab 3 of window id 77" in script:
            closed.append(1)
        return 0, "0"
    monkeypatch.setattr(registry, "sh", sh)
    monkeypatch.setattr(registry, "osa", osa)
    asyncio.run(tabs.close_recorded(0.0))
    assert closed == []


# 4. work that fails while being cancelled for its budget is still "ran out of time"
def test_error_while_cancelling_is_still_a_timeout(monkeypatch):
    monkeypatch.setattr(jobs, "get_job", lambda jid: {"id": jid})
    monkeypatch.setattr(jobs, "active_seconds", lambda j: 999)

    async def work():
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            raise RuntimeError("cleanup failed")

    async def go():
        try:
            await agents._within_budget("j", 1, work())
        except asyncio.TimeoutError:
            return "timeout"
        except RuntimeError:
            return "failed"
    assert asyncio.run(go()) == "timeout"
