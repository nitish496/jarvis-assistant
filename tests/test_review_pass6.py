"""Tests for the bugs found by the sixth code-review pass. Each was written to fail before its fix."""
import asyncio
import hashlib

import pytest

from jarvis import agents
from jarvis import brain as B
from jarvis.core import hub
from jarvis.tools import registry


# 1. common spoken approvals still approve
@pytest.mark.parametrize("text", ["yes of course", "yes go for it", "సరే పంపు", "yes absolutely", "हाँ भेज दो"])
def test_spoken_approvals_with_common_follow_ups(text):
    from jarvis.core import answer_of
    assert answer_of(text) is True


# 2. the away-key migration waits until mail was actually read
def test_key_migration_waits_for_mail_rows(monkeypatch):
    from jarvis import away
    old = hashlib.sha1("mail|Prof|Lab".encode()).hexdigest()[:16]
    state = {"away": True, "drafts": [], "seen": [old]}
    monkeypatch.setattr(away, "_load", lambda: state)
    monkeypatch.setattr(away, "_save", lambda d: state.update(d))
    written = []

    async def write_draft(r):
        written.append(r.get("id"))
        return "draft"
    monkeypatch.setattr(away, "write_draft", write_draft)
    asyncio.run(away.check(hub, rows=[]))                       # Mail was closed: nothing read yet
    row = {"source": "mail", "who": "Prof", "texts": ["Lab"], "id": "<1@example.edu>", "subject": "Lab"}
    asyncio.run(away.check(hub, rows=[row]))                    # now it is read: still handled already
    assert written == []


# 3.-6. tab cleanup
@pytest.fixture
def safari(tmp_path, monkeypatch):
    """A fake Safari window (id 7): a list of tab addresses. Opening adds a tab at the end."""
    from jarvis import tabs
    monkeypatch.setattr(tabs, "FILE", tmp_path / "tabs.json")
    monkeypatch.setattr(tabs, "LOAD_WAIT", 0)
    st = {"tabs": ["https://news.example.com/"], "closed": [], "front": "Safari"}

    async def sh(cmd, timeout=None):
        if cmd[0] == "open":
            st["tabs"].append(cmd[-1])
            return 0, ""
        return (0, "") if cmd[-1] == "Safari" else (1, "")

    async def osa(script, timeout=None):
        if "frontmost is true" in script:
            return 0, st["front"]
        if "index of current tab" in script:
            n = len(st["tabs"])
            return 0, f"{n}|{n}|{st['tabs'][-1]}|7"
        if script.startswith('tell application "Safari" to return URL of tab'):
            i = int(script.split("tab ", 1)[1].split(" ", 1)[0])
            return (0, st["tabs"][i - 1]) if i <= len(st["tabs"]) else (1, "no tab")
        if script.startswith('tell application "Safari" to close tab'):
            i = int(script.split("tab ", 1)[1].split(" ", 1)[0])
            st["closed"].append(st["tabs"].pop(i - 1))
            return 0, "1"
        if "repeat with w in windows" in script:                 # the address search
            conds = script.split("if tabURL is not \"\" and (", 1)[1].split(") then", 1)[0]
            n = 0
            for t in list(st["tabs"]):
                hit = False
                for c in conds.split(" or "):
                    op, val = ("starts with", c.split("starts with ", 1)[1]) if "starts with" in c else \
                        ("is", c.split("tabURL is ", 1)[1])
                    val = val.strip().strip('"')
                    hit = hit or (t == val if op == "is" else t.startswith(val))
                if hit:
                    st["tabs"].remove(t)
                    st["closed"].append(t)
                    n += 1
            return 0, str(n)
        return 0, ""
    monkeypatch.setattr(registry, "sh", sh)
    monkeypatch.setattr(registry, "osa", osa)
    return st


def test_shifted_tab_of_another_host_is_not_closed(safari):
    """Jarvis's Google search tab moved; his own Gmail tab now sits at its old place: Gmail stays."""
    from jarvis import tabs

    async def go():
        await tabs.open_page("https://www.google.com/search?q=foo")
        await asyncio.sleep(0.05)
        safari["tabs"].remove("https://news.example.com/")          # he closed an earlier tab: indices shift
        safari["tabs"].append("https://mail.google.com/mail/u/0/#inbox")
        return await tabs.close_recorded(0.0)
    asyncio.run(go())
    assert "https://mail.google.com/mail/u/0/#inbox" not in safari["closed"]
    assert safari["closed"] == ["https://www.google.com/search?q=foo"]     # found by its address instead


def test_same_page_opened_twice_closes_both_tabs(safari):
    from jarvis import tabs

    async def go():
        for _ in range(2):
            await tabs.open_page("https://www.google.com/search?q=x")
            await asyncio.sleep(0.05)
        return await tabs.close_recorded(0.0)
    assert asyncio.run(go()) == 2 and safari["tabs"] == ["https://news.example.com/"]


def test_unlearned_search_tab_with_changed_address_is_left_open(safari):
    """Changed in pass 9: there is no "starts with" search any more. It also matched his own search for the same
    words (the site adds the same parameters to his tab), so a tab whose identity was not learned and whose address
    changed is left open: when in doubt, leave the tab open."""
    from jarvis import tabs
    safari["front"] = "Dashboard"                                     # he switched app: nothing learned

    async def go():
        await tabs.open_page("https://google.com/search?q=foo")
        await asyncio.sleep(0.05)
        safari["tabs"][-1] = "https://www.google.com/search?q=foo&sca_esv=1"
        return await tabs.close_recorded(0.0)
    assert asyncio.run(go()) == 0


def test_unlearned_search_tab_with_its_address_is_closed(safari):
    from jarvis import tabs
    safari["front"] = "Dashboard"

    async def go():
        await tabs.open_page("https://google.com/search?q=foo")
        await asyncio.sleep(0.05)
        return await tabs.close_recorded(0.0)
    assert asyncio.run(go()) == 1


# 7. "what do you know about me" returns his notes
def test_recall_about_himself_returns_notes(tmp_path, monkeypatch):
    from jarvis import memory
    from jarvis import config as _c; monkeypatch.setattr(_c, "MEMORY_FILE", tmp_path / "memory.json")
    memory.add("His name is Alex", "identity")
    assert memory.context("me", require_match=True) == ["His name is Alex"]
    assert memory.context("dentist", require_match=True) == []


# 8. "stop it" with a question waiting also stops what is running
def test_typed_stop_phrase_also_interrupts(monkeypatch):
    monkeypatch.setattr(hub, "_listeners", [])
    stops = []

    async def go():
        hub.bind_loop(asyncio.get_running_loop())
        hub._pending.clear()
        hub._pending_info.clear()
        ask = asyncio.ensure_future(hub.ask_permission("Delete files", "trash", timeout=5))
        await asyncio.sleep(0.01)
        hub._stop_hooks.append(lambda: stops.append(1))
        try:
            hub.submit("stop it", "typed")
        finally:
            hub._stop_hooks.pop()
        return await ask
    assert asyncio.run(go()) is False and stops


# 9. Changed in pass 12: a reminder that ends in "?" may really ask ("Shall I draft a study summary, sir?"), and a
# yes meant for it must not allow a job's risky step. After it, a yes is not the job's (the job keeps waiting).
def test_reminder_question_does_not_block_a_job_yes(monkeypatch):
    monkeypatch.setattr(hub, "transcript", [
        {"role": "jarvis", "text": agents.ASK_LINE},
        {"role": "jarvis", "text": "Sir, a reminder: did you call mom?"},
        {"role": "user", "text": "yes"}])
    assert B._job_just_asked() is False
    monkeypatch.setattr(hub, "transcript", [
        {"role": "jarvis", "text": agents.ASK_LINE},
        {"role": "jarvis", "text": "Sir, a reminder: call mom."},
        {"role": "user", "text": "yes"}])
    # Changed in pass 17: a reminder that only tells ends the job's question too (his "okay" may be for it).
    assert B._job_just_asked() is False


# 10. "ok jarvis" is not an approval
def test_ok_jarvis_is_not_an_approval():
    from jarvis.core import answer_of
    assert answer_of("ok jarvis") is None and answer_of("okay jarvis") is None
    assert answer_of("yes jarvis") is True


# 11. a tab not found is not counted as closed
def test_tab_not_found_is_not_counted(tmp_path, monkeypatch):
    from jarvis import tabs
    monkeypatch.setattr(tabs, "FILE", tmp_path / "tabs.json")
    tabs._save([{"url": "https://chatgpt.com/?q=a", "at": 0, "tabs": [{"app": "Google Chrome", "tabid": 5}]}])

    async def sh(cmd, timeout=None):
        return (0, "") if cmd[-1] == "Google Chrome" else (1, "")

    async def osa(script, timeout=None):
        if "then return URL of t" in script:
            return 0, "https://chatgpt.com/c/x"
        if "close t" in script:
            return 0, "0"                                           # gone meanwhile
        return 0, "0"
    monkeypatch.setattr(registry, "sh", sh)
    monkeypatch.setattr(registry, "osa", osa)
    assert asyncio.run(tabs.close_recorded(0.0)) == 0


# 12. promotional word forms are still noise
def test_noise_word_forms():
    from jarvis.tools.mail import judge
    assert judge("Shop", "deals@example.com", "Last day: discounted courses for you")[0] < 2
    assert judge("Shop", "deals@example.com", "Exclusive offers inside")[0] < 0
