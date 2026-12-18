"""Tests for the bugs found by the seventh code-review pass. Each was written to fail before its fix."""
import asyncio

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


# 1. his own longer search is not closed with Jarvis's shorter one
def test_search_prefix_needs_a_parameter_boundary():
    # Changed in pass 9: no address is matched by its start any more, so his longer search is never a match.
    from jarvis import tabs
    keys = tabs._match("https://www.google.com/search?q=python")
    assert "https://www.google.com/search?q=python+tutorial" not in keys
    assert not hasattr(tabs, "_prefixes")


# 2. learned landing pages and plain home pages are never searched by address
def test_address_search_skips_seen_and_home_pages(tmp_path, monkeypatch):
    from jarvis import tabs
    monkeypatch.setattr(tabs, "FILE", tmp_path / "tabs.json")
    tabs._save([{"url": "https://accounts.google.com/AccountChooser?continue=x", "at": 0,
                 "seen": "https://mail.google.com/mail/u/0/#inbox"},
                {"url": "https://youtube.com", "at": 0}])
    scripts = []

    async def sh(cmd, timeout=None):
        return (0, "") if cmd[-1] == "Safari" else (1, "")

    async def osa(script, timeout=None):
        scripts.append(script)
        return 0, "0"
    monkeypatch.setattr(registry, "sh", sh)
    monkeypatch.setattr(registry, "osa", osa)
    asyncio.run(tabs.close_recorded(0.0))
    joined = "\n".join(scripts)
    assert "mail.google.com" not in joined and "youtube.com" not in joined
    assert "AccountChooser" in joined


# 3. a tab found by identity is closed only while it shows the address Jarvis saw
def test_identity_tab_must_still_show_the_same_address(tmp_path, monkeypatch):
    from jarvis import tabs
    monkeypatch.setattr(tabs, "FILE", tmp_path / "tabs.json")
    tabs._save([{"url": "https://www.youtube.com/results?search_query=lofi", "at": 0,
                 "tabs": [{"app": "Safari", "win": 7, "tab": 5}]}])
    closed = []

    async def sh(cmd, timeout=None):
        return (0, "") if cmd[-1] == "Safari" else (1, "")

    async def osa(script, timeout=None):
        if "return URL of tab 5" in script:
            return 0, "https://www.youtube.com/watch?v=his-video"       # he is watching something there
        if "close tab 5 of window id 7" in script:
            closed.append(script)
        return 0, "0"
    monkeypatch.setattr(registry, "sh", sh)
    monkeypatch.setattr(registry, "osa", osa)
    asyncio.run(tabs.close_recorded(0.0))
    assert closed == []                 # (the address search for the results page cannot match his video)


# 4. "stop it" after a job's question is a stop
# (Changed in pass 11: "never mind" and "cancel" also refuse the step; see test_review_pass11.)
@pytest.mark.parametrize("text", ["stop it", "stop stop"])
def test_stop_phrases_after_a_job_question_stop(monkeypatch, text):
    monkeypatch.setattr(hub, "transcript", [{"role": "jarvis", "text": agents.ASK_LINE}, {"role": "user", "text": text}])
    j = jobs.create("job S")
    aid = jobs.request_approval(j["id"], "send_mail", {}, "S")
    stops = []
    monkeypatch.setattr(hub, "interrupt", lambda *a, **k: stops.append(1))
    asyncio.run(B.Brain._fast_path(_Spoken(), text))
    assert stops and jobs.get_job(j["id"])["approvals"][0]["state"] == "pending"
    jobs.answer_approval(j["id"], aid, False)


# 5. more ways of saying yes
@pytest.mark.parametrize("text", ["yes, I'm sure", "yes I do", "sure, why not", "yes let's do it"])
def test_more_spoken_yeses(text):
    from jarvis.core import answer_of
    assert answer_of(text) is True


# 6. a routine whose later step no longer passes the gate runs nothing
def test_routine_checks_every_step_before_running(monkeypatch):
    from jarvis import learned
    monkeypatch.setattr(learned, "lookup", lambda text: [("add_task", {"title": "x"}), ("no_such_tool", {})])
    ran = []

    async def execute(name, args):
        ran.append(name)
        return True, "ok"
    monkeypatch.setattr(registry, "execute", execute)
    assert asyncio.run(learned.replay("add x and do the thing")) is None and ran == []


# 7. a mail that could not be read is tried again before giving up, and the give-up is shown
def test_unreadable_mail_is_retried_then_reported(monkeypatch):
    from jarvis import prepared
    from jarvis.tools import mail
    monkeypatch.setattr(prepared, "RETRY_WAIT", 0)
    tries, acts = [], []

    async def running(app):
        return True                       # (pass 13: retries only while Mail is open)
    monkeypatch.setattr(mail, "_running", running)

    async def text(mid, limit=2500):
        tries.append(mid)
        return ""
    monkeypatch.setattr(mail, "message_text", text)
    monkeypatch.setattr(hub, "activity", lambda t, kind="info", *a: acts.append(t))
    asyncio.run(prepared._draft_mail_reply({"id": "<a@example.com>", "sender": "Ana", "subject": "Hi"}))
    assert len(tries) == prepared.READ_TRIES and any("Ana" in a for a in acts)


# 8. a title that starts with "the list" keeps it
def test_title_the_list_of_books_is_kept(monkeypatch):
    ran = []

    async def execute(name, args):
        ran.append(args["title"])
        return True, "ok"
    monkeypatch.setattr(registry, "execute", execute)
    for text in ("add a task called the list of books to buy", "add a task to my list: buy milk",
                 "add a task to my list buy bread"):
        asyncio.run(B.Brain._fast_path(_Spoken(), text))
    assert ran == ["the list of books to buy", "buy milk", "buy bread"]


# 9. the stop line does not promise more than the kill switch keeps
def test_stopped_line_mentions_restart():
    assert "restart" in agents.STOPPED_LINE


def test_stop_everything_reply_mentions_restart(monkeypatch):
    said = []
    monkeypatch.setattr(agents, "stop_all", lambda: 0)
    s = _Spoken()

    async def reply(text):
        said.append(text)
    s._reply_short = reply
    asyncio.run(B.Brain._fast_path(s, "stop everything"))
    assert said and "restart" in said[0]
