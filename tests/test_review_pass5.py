"""Tests for the bugs found by the fifth code-review pass. Each was written to fail before its fix."""
import asyncio
import hashlib
from pathlib import Path

import pytest

from jarvis import agents, jobs
from jarvis import brain as B
from jarvis.core import hub
from jarvis.tools import registry

ROOT = Path(__file__).resolve().parent.parent


class _Spoken:
    quiet = False

    def __init__(self):
        self.said = []

    async def _reply_short(self, text):
        self.said.append(text)
        hub.say("jarvis", text)


# 1. a spoken "Don’t" (curly apostrophe) answers no
def test_curly_apostrophe_answers():
    from jarvis.core import answer_of
    assert answer_of("Don’t.") is False and answer_of("Don’t do it") is False


# 2. a title that starts with "the list..." keeps its words
def test_title_starting_with_list_words_is_kept(monkeypatch):
    ran = []

    async def execute(name, args):
        ran.append(args)
        return True, "ok"
    monkeypatch.setattr(registry, "execute", execute)
    asyncio.run(B.Brain._fast_path(_Spoken(), "add a task: the listening test"))
    asyncio.run(B.Brain._fast_path(_Spoken(), "add a task to my list: buy milk"))
    assert [r["title"] for r in ran] == ["the listening test", "buy milk"]


# 3. and 4. a tab Jarvis opened is closed by its identity, whatever its address became later
@pytest.fixture
def browser(tmp_path, monkeypatch):
    """A fake Safari: one window (id 7) whose tabs are a list of addresses; Jarvis's tab is the newest."""
    from jarvis import tabs
    monkeypatch.setattr(tabs, "FILE", tmp_path / "tabs.json")
    monkeypatch.setattr(tabs, "LOAD_WAIT", 0)
    state = {"tabs": ["https://mail.google.com/mail/u/0/#inbox"], "closed": []}

    async def sh(cmd, timeout=None):
        if cmd[0] == "open":
            state["tabs"].append(cmd[-1])
            return 0, ""
        return (0, "") if cmd[-1] == "Safari" else (1, "")

    async def osa(script, timeout=None):
        if "frontmost is true" in script:
            return 0, "Safari"
        if "index of current tab" in script:
            n = len(state["tabs"])
            return 0, f"{n}|{n}|{state['tabs'][-1]}|7"
        if script.startswith("tell application \"Safari\" to return URL of tab"):
            i = int(script.split("tab ", 1)[1].split(" ", 1)[0])
            return (0, state["tabs"][i - 1]) if i <= len(state["tabs"]) else (1, "no tab")
        if script.startswith("tell application \"Safari\" to close tab"):
            i = int(script.split("tab ", 1)[1].split(" ", 1)[0])
            state["closed"].append(state["tabs"].pop(i - 1))
            return 0, ""
        return 0, "0"                                       # the address pass: nothing else to close
    monkeypatch.setattr(registry, "sh", sh)
    monkeypatch.setattr(registry, "osa", osa)
    return state


def test_tab_whose_address_changed_later_is_left_open(browser):
    """Changed in pass 7. Pass 5 closed a tab by its identity whatever it showed later; pass 7 showed that this
    also closes a tab he has gone on to use (Jarvis's search tab where he now watches a video). When in doubt the
    tab stays open: only a tab still showing the address Jarvis saw is closed."""
    from jarvis import tabs

    async def go():
        await tabs.open_page("https://chatgpt.com/?q=hello")
        await asyncio.sleep(0.05)
        browser["tabs"][-1] = "https://chatgpt.com/c/abc"          # moved after the address was read
        return await tabs.close_recorded(0.0)
    assert asyncio.run(go()) == 0
    assert browser["closed"] == []
    assert "https://mail.google.com/mail/u/0/#inbox" in browser["tabs"]          # his own tab stays


def test_tab_still_showing_its_address_is_closed(browser):
    from jarvis import tabs

    async def go():
        await tabs.open_page("https://chatgpt.com/?q=hello")
        await asyncio.sleep(0.05)
        return await tabs.close_recorded(0.0)
    assert asyncio.run(go()) == 1
    assert browser["closed"] == ["https://chatgpt.com/?q=hello"]


def test_tab_in_its_place_on_another_site_is_left_alone(browser):
    from jarvis import tabs

    async def go():
        await tabs.open_page("https://chatgpt.com/?q=hello")
        await asyncio.sleep(0.05)
        browser["tabs"][-1] = "https://www.bbc.co.uk/news"         # he used that tab for something else
        return await tabs.close_recorded(0.0)
    asyncio.run(go())
    assert browser["closed"] == []


def test_named_browser_tab_is_tracked_too(monkeypatch):
    src = (ROOT / "jarvis" / "tools" / "apps.py").read_text()
    body = src.split("from jarvis.tabs import front_tab, record", 1)[1].split("return", 1)[0]
    assert "track(url, before)" in body           # (pass 10: with the tabs seen before the open)


# 5. with two jobs waiting, the second "yes" reaches the second job
def test_second_yes_reaches_the_second_job(monkeypatch):
    monkeypatch.setattr(hub, "transcript", [])
    monkeypatch.setattr(hub, "_listeners", [])
    a = jobs.create("job A")
    b = jobs.create("job B")
    aid = jobs.request_approval(a["id"], "send_mail", {}, "A")
    hub.say("jarvis", agents.ASK_LINE)
    bid = jobs.request_approval(b["id"], "send_mail", {}, "B")
    hub.say("jarvis", agents.ASK_LINE)
    s = _Spoken()
    for _ in range(2):
        hub.say("user", "yes")
        assert asyncio.run(B.Brain._fast_path(s, "yes")) is True
    assert jobs.get_job(a["id"])["approvals"][0]["state"] == "allowed"
    assert jobs.get_job(b["id"])["approvals"][0]["state"] == "allowed"


# 6. recall finds a note by another form of the word, and "my" alone is no match
def test_recall_matches_word_forms(tmp_path, monkeypatch):
    from jarvis import memory
    from jarvis import config as _c; monkeypatch.setattr(_c, "MEMORY_FILE", tmp_path / "memory.json")
    memory.add("His exam is on 19 November", "plans")
    memory.add("My bike is red", "things")
    got = memory.context("my exams", require_match=True)
    assert got == ["His exam is on 19 November"]


# 7. "ok thanks" does not approve a waiting question; "yes, thank you" still does
def test_ok_thanks_is_not_an_approval():
    from jarvis.core import answer_of
    assert answer_of("ok thanks") is None and answer_of("ok thank you") is None
    assert answer_of("yes, thank you") is True


# 8. after the key change, only mail handled before it is skipped; a new mail with the same subject is not
def test_old_keys_are_migrated_once(monkeypatch):
    from jarvis import away
    first = {"source": "mail", "who": "Prof", "texts": ["Lab"], "id": "<1@example.edu>", "subject": "Lab"}
    second = dict(first, id="<2@example.edu>")
    old = hashlib.sha1("mail|Prof|Lab".encode()).hexdigest()[:16]
    state = {"away": True, "drafts": [], "seen": [old]}
    monkeypatch.setattr(away, "_load", lambda: state)
    monkeypatch.setattr(away, "_save", lambda d: state.update(d))
    written = []

    async def write_draft(r):
        written.append(r["id"])
        return "draft"
    monkeypatch.setattr(away, "write_draft", write_draft)
    asyncio.run(away.check(hub, rows=[first]))                 # the mail handled before the upgrade: skipped
    assert written == []
    asyncio.run(away.check(hub, rows=[first, second]))         # a new mail, same sender and subject: drafted
    assert written == ["<2@example.edu>"]


# 9. and 10. no dead code left behind
def test_no_dead_helpers():
    from jarvis import jobs as j
    from jarvis.voice import controller
    assert not hasattr(controller, "_answer") and not hasattr(j, "add_wait")


# 11. the menu bar can resume background work
def test_menu_has_resume():
    src = (ROOT / "jarvis" / "menubar.py").read_text()
    assert "Resume Background Work" in src and "resume_all" in src
