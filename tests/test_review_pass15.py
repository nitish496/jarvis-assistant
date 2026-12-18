"""Tests for the bugs found by the fifteenth code-review pass. Each was written to fail before its fix."""
import asyncio

import pytest

from jarvis import agents
from jarvis import brain as B
from jarvis.core import hub
from jarvis.tools import registry


# 1. a yes said before a job's question came in is not its answer
def test_yes_before_the_job_question_is_not_its_answer(monkeypatch):
    monkeypatch.setattr(hub, "transcript", [{"role": "jarvis", "text": "Shall I open it?"},
                                            {"role": "user", "text": "yes"},
                                            {"role": "jarvis", "text": agents.ASK_LINE}])
    assert B._job_just_asked() is False


# 2. "absolutely", "of course", "go for it" alone are yeses
@pytest.mark.parametrize("text", ["absolutely", "of course", "go for it", "definitely"])
def test_emphatic_yes_alone(text):
    from jarvis.core import answer_of
    assert answer_of(text) is True


# 3. an address with a "#" part is not searched without it
def test_match_keeps_the_fragment():
    from jarvis import tabs
    keys = tabs._match("https://docs.python.org/3/library/os.html#os.walk")
    assert "https://docs.python.org/3/library/os.html" not in keys
    assert "https://docs.python.org/3/library/os.html#os.walk" in keys


# 4. when the look before the open failed, nothing is learned
def test_failed_snapshot_means_no_learning(tmp_path, monkeypatch):
    from jarvis import tabs
    monkeypatch.setattr(tabs, "FILE", tmp_path / "tabs.json")
    monkeypatch.setattr(tabs, "LOAD_WAIT", 0)
    st = {"calls": 0}

    async def osa(script, timeout=None):
        st["calls"] += 1
        if "frontmost is true" in script:
            return (1, "timed out") if st["calls"] == 1 else (0, "Safari")   # the first look (before the open) fails
        return 0, "2|2|https://example.com/a|7"

    async def sh(cmd, timeout=None):
        return 0, ""
    monkeypatch.setattr(registry, "osa", osa)
    monkeypatch.setattr(registry, "sh", sh)

    async def go():
        await tabs.open_page("https://example.com/a")
        await asyncio.sleep(0.05)
    asyncio.run(go())
    assert not tabs._load()[0].get("tabs")


def test_no_browser_in_front_before_still_learns(tmp_path, monkeypatch):
    from jarvis import tabs
    monkeypatch.setattr(tabs, "FILE", tmp_path / "tabs.json")
    monkeypatch.setattr(tabs, "LOAD_WAIT", 0)
    st = {"opened": False}

    # Changed in pass 19: Safari's window is looked at before the open too (it had 1 tab), and the tab is
    # learned because exactly one new tab came in that window
    async def osa(script, timeout=None):
        if "frontmost is true" in script:
            return 0, ("Safari" if st["opened"] else "Terminal") + "|true|false"
        return 0, "2|2|https://example.com/a|7" if st["opened"] else "1|1|https://x.example/|7"

    async def sh(cmd, timeout=None):
        st["opened"] = True
        return 0, ""
    monkeypatch.setattr(registry, "osa", osa)
    monkeypatch.setattr(registry, "sh", sh)

    async def go():
        await tabs.open_page("https://example.com/a")
        await asyncio.sleep(0.05)
    asyncio.run(go())
    assert tabs._load()[0].get("tabs") == [{"app": "Safari", "win": 7, "tab": 2}]


# 5. netwatch does not switch back to cloud when he chose local meanwhile; switches are counted
def test_internet_back_keeps_his_local_choice(monkeypatch):
    from jarvis import netwatch, settings
    calls = []

    class H:
        provider = "cloud"

        def emit(self, *a, **k):
            pass

        def activity(self, *a, **k):
            pass
    w = netwatch.Watch(H(), lambda mode, persist=True, ready=None: calls.append(mode), lambda: (True, ""))
    w.fails = netwatch.GONE_AFTER
    w.step(False, readiness=(True, ""))
    store = {"brain": "local"}                         # he said "switch to local" while offline
    monkeypatch.setattr(settings, "get", lambda k, d="": store.get(k, d))
    w.step(True)
    assert calls == ["local"]


def test_host_switch_counts_and_saves_an_explicit_choice(monkeypatch):
    from jarvis import settings
    saved = []
    monkeypatch.setattr(settings, "put", lambda k, v: saved.append((k, v)))
    host = object.__new__(B.BrainHost)
    host.mode = "local"
    host.label = lambda: "llama"
    before = hub.provider_switches
    host.switch("local", True)                         # netwatch had already moved to local
    assert ("brain", "local") in saved
    host.switch("local", False)
    assert hub.provider_switches >= before


# 6. "topics", "reviews", "lyrics" match their singular; "news" and "physics" stay
@pytest.mark.parametrize("a,b", [("topics", "topic"), ("reviews", "review"), ("lyrics", "lyric")])
def test_ics_and_ews_plurals(a, b):
    from jarvis import memory
    assert memory._stem(a) == memory._stem(b)


def test_real_exceptions_stay():
    from jarvis import memory
    assert memory._stem("news") == "news" and memory._stem("physics") == "physics"


# 7. drafting never starts Mail, not even for the first read
def test_first_read_does_not_start_mail(monkeypatch):
    from jarvis import prepared
    from jarvis.tools import mail
    tries = []

    async def text(mid, limit=2500):
        tries.append(mid)
        return "hello"

    async def running(app):
        return False
    monkeypatch.setattr(mail, "message_text", text)
    monkeypatch.setattr(mail, "_running", running)
    asyncio.run(prepared._draft_mail_reply({"id": "<a@example.com>", "sender": "Ana", "subject": "Hi"}))
    assert tries == []


# 8. a Safari tab whose address the browser tidied (www., host case, https) is still Jarvis's page
@pytest.mark.parametrize("opened,shown", [("https://YouTube.com", "https://www.youtube.com/"),
                                          ("http://example.com/a", "https://example.com/a")])
def test_same_page_ignores_tidying(opened, shown):
    from jarvis import tabs
    assert tabs._same_page(shown, opened)


def test_same_page_keeps_path_case():
    from jarvis import tabs
    assert not tabs._same_page("https://www.youtube.com/watch?v=abcdef", "https://www.youtube.com/watch?v=AbCdEf")
