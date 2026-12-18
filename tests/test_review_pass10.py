"""Tests for the bugs found by the tenth code-review pass. Each was written to fail before its fix."""
import asyncio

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


# 1. a request that starts with a yes word still reaches the brain while a question waits
@pytest.mark.parametrize("text", ["ok open safari", "do it later", "sure, what's the time", "ok send it to ana"])
def test_request_starting_with_yes_is_not_asked_again(text):
    from jarvis.core import answer_of, unclear_answer
    assert answer_of(text) is None and unclear_answer(text) is False


# (pass 9's case, kept: a yes about the thing asked is a yes)
@pytest.mark.parametrize("text", ["yes send the email", "yes, send the reply"])
def test_yes_about_the_thing_asked_is_yes(text):
    from jarvis.core import answer_of
    assert answer_of(text) is True


# 4. a yes with "and" in it is a yes
@pytest.mark.parametrize("text", ["yes go ahead and do it", "sure, go ahead and send it"])
def test_yes_with_and_is_yes(text):
    from jarvis.core import answer_of
    assert answer_of(text) is True


# 2. a to-do whose title says "background" is a to-do
def test_task_about_background_is_a_todo(monkeypatch):
    ran, started = [], []

    async def execute(name, args):
        ran.append(args["title"])
        return True, "ok"
    monkeypatch.setattr(registry, "execute", execute)
    monkeypatch.setattr(agents, "start", lambda goal, **kw: started.append(goal) or {"goal": goal, "id": "x"})
    asyncio.run(B.Brain._fast_path(_Spoken(), "create a task to research background music"))
    assert ran == ["research background music"] and started == []


# 3. a tab of his own opened during the wait is not taken for Jarvis's
def test_his_own_new_tab_is_not_learned(tmp_path, monkeypatch):
    from jarvis import tabs
    monkeypatch.setattr(tabs, "FILE", tmp_path / "tabs.json")
    monkeypatch.setattr(tabs, "LOAD_WAIT", 0)
    st = {"tabs": ["https://news.example.com/"]}

    async def sh(cmd, timeout=None):
        if cmd[0] == "open":
            st["tabs"].append(cmd[-1])
            st["tabs"].append("https://www.youtube.com/watch?v=his")      # he presses Cmd-T and opens his own
            return 0, ""
        return (0, "") if cmd[-1] == "Safari" else (1, "")

    async def osa(script, timeout=None):
        if "frontmost is true" in script:
            return 0, "Safari"
        if "index of current tab" in script:
            n = len(st["tabs"])
            return 0, f"{n}|{n}|{st['tabs'][-1]}|7"
        return 0, "0"
    monkeypatch.setattr(registry, "sh", sh)
    monkeypatch.setattr(registry, "osa", osa)

    async def go():
        await tabs.open_page("https://www.youtube.com/results?search_query=x")
        await asyncio.sleep(0.05)
    asyncio.run(go())
    x = tabs._load()[0]
    assert not x.get("tabs") and not x.get("seen")


def test_jarvis_own_new_tab_is_still_learned(tmp_path, monkeypatch):
    from jarvis import tabs
    monkeypatch.setattr(tabs, "FILE", tmp_path / "tabs.json")
    monkeypatch.setattr(tabs, "LOAD_WAIT", 0)
    st = {"tabs": ["https://news.example.com/"]}

    async def sh(cmd, timeout=None):
        if cmd[0] == "open":
            st["tabs"].append("https://chatgpt.com/c/abc")
            return 0, ""
        return (0, "") if cmd[-1] == "Safari" else (1, "")

    async def osa(script, timeout=None):
        if "frontmost is true" in script:
            return 0, "Safari"
        if "index of current tab" in script:
            n = len(st["tabs"])
            return 0, f"{n}|{n}|{st['tabs'][-1]}|7"
        return 0, "0"
    monkeypatch.setattr(registry, "sh", sh)
    monkeypatch.setattr(registry, "osa", osa)

    async def go():
        await tabs.open_page("https://chatgpt.com/?q=hi")
        await asyncio.sleep(0.05)
    asyncio.run(go())
    assert tabs._load()[0].get("tabs") == [{"app": "Safari", "win": 7, "tab": 2}]


# 5. a mail with no Message-ID is not looked up, nor retried for minutes
def test_missing_message_id_is_not_looked_up(monkeypatch):
    from jarvis.tools import mail
    scripts = []

    async def osa(script, timeout=None):
        scripts.append(script)
        return 0, "text"
    monkeypatch.setattr(registry, "osa", osa)
    assert asyncio.run(mail.message_text("missing value")) == "" and scripts == []


def test_missing_message_id_is_not_retried(monkeypatch):
    from jarvis import prepared
    from jarvis.tools import mail
    monkeypatch.setattr(prepared, "RETRY_WAIT", 0)
    tries = []

    async def text(mid, limit=2500):
        tries.append(mid)
        return ""
    monkeypatch.setattr(mail, "message_text", text)
    monkeypatch.setattr(hub, "activity", lambda *a, **k: None)
    asyncio.run(prepared._draft_mail_reply({"id": "missing value", "sender": "Ana", "subject": "Hi"}))
    assert len(tries) <= 1


# 6. "stop it" said to a question stops quietly, as typing it does
def test_spoken_stop_it_interrupts_without_announcing():
    from jarvis.voice.controller import VoiceController
    vc = object.__new__(VoiceController)
    calls = []

    class Speaker:
        def stop(self):
            pass

    class Loop:
        def call_soon_threadsafe(self, fn, *a):
            fn(*a)

    class Hub:
        has_pending_permission = True
        loop = Loop()

        def resolve_permission(self, rid, ok):
            pass

        def interrupt_threadsafe(self, announce=True):
            calls.append(announce)
    vc.hub, vc.speaker, vc.events, vc.on_decision = Hub(), Speaker(), [], None
    vc._clock, vc.stats = 0.0, {"submitted": 0}
    vc._act("stop it", via="voice")
    assert calls == [False]
