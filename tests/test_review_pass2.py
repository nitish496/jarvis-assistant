"""Tests for the bugs found by the second code-review pass."""
import asyncio
import datetime as dt
from pathlib import Path

import pytest

from jarvis import agents, config, jobs
from jarvis import brain as B
from jarvis.core import hub
from jarvis.tools import registry


# 1. a no-tool turn after a tool turn still defines the tools (the API needs them), but may not use them
def test_chat_after_a_tool_turn_defines_tools_but_forbids_them():
    b = B.Brain(speak=lambda s: None)
    b.history = [
        {"role": "user", "content": "open safari"},
        {"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "open_app", "input": {}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}]},
        {"role": "assistant", "content": "Opened."},
        {"role": "user", "content": "thanks"},
    ]
    b._chat_only = True
    kw = b._request()
    assert kw["tools"] and kw["tool_choice"] == {"type": "none"}
    b.history = [{"role": "user", "content": "thanks"}]              # no tool blocks: nothing to define
    kw = b._request()
    assert "tools" not in kw and "tool_choice" not in kw
    b._chat_only = False
    assert "tool_choice" not in b._request()


# 2. and 3. mail words: "% off" is noise again, and the other forms of the urgent words count
def test_mail_noise_and_word_forms():
    from jarvis.tools.mail import judge
    assert judge("Shop", "deals@example.com", "Flat 50% off on everything")[0] < 0
    for subject, word in (("Your subscription expired", "expire"), ("Registered for the workshop", "register"),
                          ("Mid-term examination timetable", "exam"), ("You are invited to the review", "invite"),
                          ("Assignment submitted", "submit"), ("Classes rescheduled", "reschedul")):
        score, why = judge("Ann", "ann@example.com", subject)
        assert score >= 2 and word in why, subject
    assert judge("Ann", "ann@example.com", "New posts in your feed")[0] == 0     # "fee" is still not in "feed"


# 4. a page that moved once loaded is still closed by the sweep
def test_safari_tab_that_redirected_is_left_open(tmp_path, monkeypatch):
    """Changed in pass 11 (pass 7 closed it through its Safari position): a Safari position is no identity, and
    after he closes an earlier tab it can point at one of his own showing the same page. When in doubt the tab
    stays open; the address Jarvis opened is still searched for."""
    from jarvis import tabs
    monkeypatch.setattr(tabs, "FILE", tmp_path / "tabs.json")
    monkeypatch.setattr(tabs, "LOAD_WAIT", 0)
    scripts = []
    opened = []

    async def sh(cmd, timeout=None):
        if cmd[0] == "open":
            opened.append(1)
        return (0, "") if cmd[-1] == "Safari" or cmd[0] == "open" else (1, "")

    async def osa(script, timeout=None):
        scripts.append(script)
        if "frontmost is true" in script:
            return 0, "Safari"
        if "index of current tab" in script:                      # (pass 10: the open adds exactly one tab)
            return 0, "3|3|https://chatgpt.com/c/abc|7" if opened else "2|2|https://news.example.com/|7"
        if "return URL of tab 3 of window id 7" in script:
            return 0, "https://chatgpt.com/c/abc"
        return 0, "1"
    monkeypatch.setattr(registry, "sh", sh)
    monkeypatch.setattr(registry, "osa", osa)

    async def go():
        await tabs.open_page("https://chatgpt.com/?q=hello")
        await asyncio.sleep(0.05)
        return await tabs.close_recorded(0.0)
    asyncio.run(go())
    assert not any("close tab 3 of window id 7" in s for s in scripts)
    assert 'tabURL is "https://chatgpt.com/c/abc"' not in scripts[-1]
    assert 'tabURL is "https://chatgpt.com/?q=hello"' in scripts[-1]


# 5. a job that already did steps is not started again on another server; the same server is not tried twice
def test_job_that_did_steps_is_not_repeated_elsewhere(monkeypatch):
    spawned = []

    class Partway:
        _parts = []

        def __init__(self, server):
            self.server = server

        async def _chat(self, goal):
            self._turn_steps = [("add_task", {"title": "x"}, True)]
            self.failed = True
    monkeypatch.setattr(hub, "spawn_agent", lambda note, name=None: spawned.append(name) or Partway(name or "claude"))
    monkeypatch.setattr(config, "cloud_chain", lambda: ["claude", "gemini"])
    monkeypatch.setattr(hub, "provider", "cloud")
    with pytest.raises(RuntimeError, match="partway"):
        asyncio.run(agents.run_on_any("", "tidy up", 5))
    assert spawned == [None]


def test_failover_skips_the_server_already_tried(monkeypatch):
    spawned = []

    class Down:
        _parts = []
        _turn_steps = []

        def __init__(self, server):
            self.server = server

        async def _chat(self, goal):
            raise RuntimeError("busy")
    monkeypatch.setattr(hub, "spawn_agent", lambda note, name=None: spawned.append(name) or Down(name or "claude"))
    monkeypatch.setattr(config, "cloud_chain", lambda: ["claude", "gemini"])
    monkeypatch.setattr(hub, "provider", "cloud")
    with pytest.raises(RuntimeError):
        asyncio.run(agents.run_on_any("", "tidy up", 5))
    assert spawned == [None, "gemini"]                 # "claude" is the one in use: not tried a second time


# 6. away mode holds replies only for mail it can send
def test_away_gathers_only_mail_app_mail(monkeypatch):
    from jarvis import away
    from jarvis.tools import inbox, mail
    monkeypatch.setattr(inbox, "whatsapp_rows", lambda: [])

    async def none():
        return []
    monkeypatch.setattr(inbox, "instagram_rows", none)

    async def rows(quiet=False):
        return [{"sender": "Dean", "subject": "Fee deadline", "score": 4, "account": "University"},
                {"sender": "Ana", "subject": "Lunch?", "score": 2, "source": "mailapp"}]
    monkeypatch.setattr(mail, "unread_rows", rows)
    got = asyncio.run(away.gather())
    assert [r["who"] for r in got] == ["Ana"]


# 7. no draft is written for a mail that cannot be read
def test_no_draft_without_the_mail_text(monkeypatch):
    from jarvis import prepared
    from jarvis.tools import mail
    spawned = []
    monkeypatch.setattr(hub, "spawn_agent", lambda note, name=None: spawned.append(1))
    monkeypatch.setattr(prepared, "RETRY_WAIT", 0)          # pass 7: an unreadable mail is tried again

    async def text(mid, limit=2500):
        return ""
    monkeypatch.setattr(mail, "message_text", text)
    asyncio.run(prepared._draft_mail_reply({"id": "<x@example.com>", "sender": "Ana", "subject": "Hi"}))
    assert spawned == []


# 8. a page opened while the sweep runs is not forgotten
def test_tab_recorded_during_a_sweep_is_kept(tmp_path, monkeypatch):
    from jarvis import tabs
    monkeypatch.setattr(tabs, "FILE", tmp_path / "tabs.json")
    tabs.record("https://www.google.com/search?q=old")

    async def sh(cmd, timeout=None):
        return (0, "") if cmd[-1] == "Safari" else (1, "")

    async def osa(script, timeout=None):
        tabs.record("https://www.google.com/search?q=new")          # opened while the script runs
        return 0, "1"
    monkeypatch.setattr(registry, "sh", sh)
    monkeypatch.setattr(registry, "osa", osa)
    asyncio.run(tabs.close_recorded(0.0))
    assert [x["url"] for x in tabs._load()] == ["https://www.google.com/search?q=new"]


# 9. a typed yes with a few more words approves the question
def test_typed_yes_with_more_words_approves(monkeypatch):
    from jarvis.core import answer_of
    assert answer_of("Yes, go ahead") is True and answer_of("ok do it") is True
    assert answer_of("no thanks, not now") is False
    assert answer_of("open safari") is None
    assert answer_of("yes and then open my mail and play some jazz") is None    # a request, not an answer
    monkeypatch.setattr(hub, "_listeners", [])

    async def go():
        hub.bind_loop(asyncio.get_running_loop())
        hub._pending.clear()
        hub._pending_info.clear()
        ask = asyncio.ensure_future(hub.ask_permission("Send the mail", "send_mail", timeout=5))
        await asyncio.sleep(0.01)
        hub.submit("Yes, go ahead", "typed")
        return await ask
    assert asyncio.run(go()) is True


# 10. the menu bar's Stop All also ends background jobs
def test_menu_stop_all_ends_jobs():
    src = (Path(__file__).resolve().parent.parent / "jarvis" / "menubar.py").read_text()
    body = src.split("def stop_all(self", 1)[1].split("\n    def ", 1)[0]
    assert "hub.interrupt_threadsafe()" in body and "agents.stop_all" in body


# 11. recall with only stop words finds nothing
def test_recall_with_no_real_words_finds_nothing(tmp_path, monkeypatch):
    from jarvis import memory
    from jarvis import config as _c; monkeypatch.setattr(_c, "MEMORY_FILE", tmp_path / "memory.json")
    memory.add("His sister is Priya", "people")
    # Changed in pass 6: a question only about him ("his", "me") asks for his notes as a whole.
    assert memory.context("his", require_match=True) == ["His sister is Priya"]
    assert memory.context("dentist", require_match=True) == []


# 12. Changed in pass 14: an announcement after a job's question ends it. His "ok" may answer the announcement,
# and a job's risky step must never be allowed by mistake (the job keeps waiting; the dashboard can answer it).
def test_job_yes_still_works_after_an_announcement(monkeypatch):
    monkeypatch.setattr(hub, "transcript", [])
    hub.transcript.append({"role": "jarvis", "text": agents.ASK_LINE})
    hub.transcript.append({"role": "jarvis", "text": "Sir, new mail needs you: the dean."})
    assert B._job_just_asked() is False
    hub.transcript.append({"role": "jarvis", "text": "Shall I add it to your tasks?"})
    assert B._job_just_asked() is False
    hub.transcript[:] = [{"role": "jarvis", "text": agents.ASK_LINE}, {"role": "user", "text": "what time is it"}]
    assert B._job_just_asked() is False


# 13. "stop everything" also stops the mail-reply writers, and nothing is announced after it
def test_stop_everything_stops_draft_writers(monkeypatch):
    from jarvis import prepared
    from jarvis.tools import mail

    class Slow:
        _parts = []

        async def _chat(self, goal):
            await asyncio.sleep(30)
    monkeypatch.setattr(hub, "spawn_agent", lambda note, name=None: Slow())
    monkeypatch.setattr(config, "cloud_chain", lambda: [])

    async def text(mid, limit=2500):
        return "hello"
    monkeypatch.setattr(mail, "message_text", text)
    monkeypatch.setattr(mail, "_running", _mail_open)          # (pass 15: Mail must be open)

    async def go():
        prepared.prepare_for([{"id": "<a@example.com>", "sender": "Ana", "subject": "Hi", "source": "mailapp"}])
        await asyncio.sleep(0.05)
        writers = list(prepared._tasks)
        agents.stop_all()
        await asyncio.sleep(0.05)
        return writers
    try:
        writers = asyncio.run(go())
        assert writers and all(t.done() for t in writers)
        assert prepared.open_items() == [] or all(x["sender"] != "Ana" for x in prepared.open_items())
    finally:
        jobs.resume_all()


# 14. a 29 February due date after this year's has passed goes to the next leap year
def test_leap_day_due_date_finds_the_next_leap_year():
    from jarvis import tasks
    assert tasks.parse_due("29 feb", today=dt.date(2028, 3, 1)) == "2032-02-29"
    assert tasks.parse_due("29 feb", today=dt.date(2026, 12, 16)) == "2028-02-29"
    assert tasks.parse_due("5 jan", today=dt.date(2026, 12, 16)) == "2027-01-05"


# 15. approving a draft says the result once
def test_approving_a_draft_is_said_once(monkeypatch):
    from jarvis import prepared
    from jarvis.tools import mail
    said = []
    monkeypatch.setattr(hub, "say", lambda role, text, *a, **k: said.append(text))

    async def send_reply(sender="", subject="", body="", message_id=""):
        return "Reply sent to Ana."
    monkeypatch.setattr(mail, "send_reply", send_reply)
    item = prepared.add("mail_reply", "Reply to Ana", "Hi Ana", sender="Ana", subject="Hi")
    assert asyncio.run(prepared.approve(item["id"])) == "Reply sent to Ana."
    assert said == []                                         # the caller says it, once
    item = prepared.add("mail_reply", "Reply to Ana", "Hi again", sender="Ana", subject="Hi")
    from jarvis import server
    asyncio.run(server._approve_draft(item["id"]))
    assert said == ["Reply sent to Ana."]


async def _mail_open(app):
    return True
