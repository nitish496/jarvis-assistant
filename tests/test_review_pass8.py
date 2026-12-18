"""Tests for the bugs found by the eighth code-review pass. Each was written to fail before its fix."""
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


# 1. the one-time key migration does not write back a copy older than what was saved while it gathered mail
def test_away_migration_keeps_changes_made_while_gathering(tmp_path, monkeypatch):
    from jarvis import away
    monkeypatch.setattr(away, "STATE", tmp_path / "away.json")
    away._save({"away": True, "drafts": [{"key": "k1", "status": "held"}], "seen": []})
    row = {"source": "mail", "who": "Ana", "texts": ["Hi"], "id": "<a@example.com>", "subject": "Hi"}

    async def gather():
        d = away._load()                      # meanwhile he approves the held reply and says he is back
        d["drafts"][0]["status"] = "sent"
        d["away"] = False
        away._save(d)
        return [row]
    monkeypatch.setattr(away, "gather", gather)

    async def write_draft(r):
        return "draft"
    monkeypatch.setattr(away, "write_draft", write_draft)
    asyncio.run(away.check(hub))
    d = away._load()
    # (key version 3 since the check after PR #6: mails without a Message-ID are keyed by when they came)
    assert d["away"] is False and d["drafts"][0]["status"] == "sent" and d.get("key_version") == 3


# 2. "stop it" said aloud to a waiting question also stops what is running, as typing it does
def test_spoken_stop_it_to_a_question_stops_too(monkeypatch):
    from jarvis.voice.controller import VoiceController
    vc = object.__new__(VoiceController)
    stopped, resolved = [], []

    class Speaker:
        def stop(self):
            stopped.append("speaker")

    class Loop:
        def call_soon_threadsafe(self, fn, *a):
            fn(*a)

    class Hub:
        has_pending_permission = True
        loop = Loop()

        def resolve_permission(self, rid, ok):
            resolved.append(ok)

        def interrupt_threadsafe(self, *a, **k):
            stopped.append("hub")
    vc.hub, vc.speaker, vc.events, vc.on_decision = Hub(), Speaker(), [], None
    vc._clock, vc.stats = 0.0, {"submitted": 0}
    vc._act("stop it", via="voice")
    assert resolved == [False] and "hub" in stopped and "speaker" in stopped


# 3. a job is moved to the next server when its only steps failed or only read
def test_failed_or_read_only_steps_do_not_block_the_next_server(monkeypatch):
    from jarvis import config
    monkeypatch.setattr(config, "cloud_chain", lambda: ["a", "b"])
    monkeypatch.setattr(hub, "provider", "cloud")
    made = []

    class Agent:
        def __init__(self, name):
            self.server, self._parts, self.failed = name, [], False
            # (Changed in pass 12: a failed step that changes things also blocks: it may have acted. Only reads.)
            self._turn_steps = [("read_webpage", {}, False), ("search_web", {"q": "x"}, True)]

        async def _chat(self, goal):
            if self.server == "a":
                raise RuntimeError("overloaded")
            self._parts.append("done")
    monkeypatch.setattr(hub, "spawn_agent", lambda note, name="a": made.append(name) or Agent(name))
    assert asyncio.run(agents.run_on_any("", "goal", None)) == "done" and made == ["a", "b"]


def test_a_step_that_changed_something_still_blocks_the_next_server(monkeypatch):
    from jarvis import config
    monkeypatch.setattr(config, "cloud_chain", lambda: ["a", "b"])
    monkeypatch.setattr(hub, "provider", "cloud")

    class Agent:
        def __init__(self, name):
            self.server, self._parts, self.failed = name, [], False
            self._turn_steps = [("add_task", {"title": "x"}, True)]

        async def _chat(self, goal):
            raise RuntimeError("overloaded")
    monkeypatch.setattr(hub, "spawn_agent", lambda note, name="a": Agent(name))
    with pytest.raises(RuntimeError, match="stopped partway"):
        asyncio.run(agents.run_on_any("", "goal", None))


# 4. a no that goes on to say yes is not a refusal
@pytest.mark.parametrize("text", ["no, go ahead", "never mind, send it", "no, ok", "cancel, yes"])
def test_mixed_no_then_yes_is_not_a_clear_answer(text):
    from jarvis.core import answer_of
    assert answer_of(text) is None


@pytest.mark.parametrize("text", ["no, don't send it", "no thanks, not now", "no no", "don't do it"])
def test_plain_refusals_stay_refusals(text):
    from jarvis.core import answer_of
    assert answer_of(text) is False


# 5. a bare weekday said on that day means next week, as reminders read it; "by friday" means today
def test_bare_weekday_on_that_day_is_next_week():
    from jarvis import tasks
    friday = dt.date(2026, 12, 18)
    assert tasks.parse_due("friday", friday) == "2026-12-25"
    assert tasks.parse_due("by friday", friday) == "2026-12-18"
    assert tasks.parse_due("this friday", friday) == "2026-12-18"


# 6. "for" and "to" stay in a title when they are part of it
@pytest.mark.parametrize("text,title", [
    ("add a task for John: review PR", "for John: review PR"),
    ("add a task to the project board", "to the project board"),
    ("create a task to buy milk", "buy milk"),
    ("create a task for tomorrow: call mom", "call mom"),
    ("add a task to my list: buy milk", "buy milk"),
])
def test_task_title_keeps_meaningful_for_and_to(monkeypatch, text, title):
    ran = []

    async def execute(name, args):
        ran.append(args["title"])
        return True, "ok"
    monkeypatch.setattr(registry, "execute", execute)
    asyncio.run(B.Brain._fast_path(_Spoken(), text))
    assert ran == [title]


# 7. "ok thanks" to a waiting question is asked again, not refused
def test_unclear_reply_to_a_question_asks_again(monkeypatch):
    said = []
    monkeypatch.setattr(hub, "_listeners", [])
    monkeypatch.setattr(hub, "_pending", {"r1": object()})
    monkeypatch.setattr(hub, "say", lambda role, text, *a, **k: said.append((role, text)))
    monkeypatch.setattr(hub, "interrupt", lambda *a, **k: said.append(("interrupt", "")))
    monkeypatch.setattr(hub, "resolve_permission", lambda *a: said.append(("resolved", "")))
    hub.submit("ok thanks")
    assert ("interrupt", "") not in said and ("resolved", "") not in said
    from jarvis.core import ASK_AGAIN
    assert ("jarvis", ASK_AGAIN) in said


# 8. a later click on the model switch wins over an earlier one still checking Ollama
def test_later_provider_click_wins(monkeypatch):
    from jarvis import server
    from jarvis import ollama_brain
    import threading
    gate = threading.Event()
    monkeypatch.setattr(ollama_brain, "ollama_ready", lambda start=False: (gate.wait(2), "")[1:] and (True, ""))
    switched = []
    monkeypatch.setattr(hub, "provider", "cloud")
    monkeypatch.setattr(hub, "set_provider", lambda mode, ready=None: switched.append(mode) or "ok")
    monkeypatch.setattr(hub, "say", lambda *a, **k: None)

    async def go():
        first = asyncio.create_task(server._switch_provider("local"))
        await asyncio.sleep(0.05)
        await server._switch_provider("cloud")
        gate.set()
        await first
    asyncio.run(go())
    assert switched == ["cloud"]
