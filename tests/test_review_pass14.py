"""Tests for the bugs found by the fourteenth code-review pass. Each was written to fail before its fix."""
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


# 1. an "ok" after a mail alert (or any announcement) is not the job's answer
@pytest.mark.parametrize("line", ["Sir, new mail needs you: from Bob, Lunch.", "Sir, a job is finished: the report.",
                                  "Good morning, sir. Two meetings today."])
def test_announcement_after_a_job_question_ends_it(monkeypatch, line):
    monkeypatch.setattr(hub, "transcript", [{"role": "jarvis", "text": agents.ASK_LINE},
                                            {"role": "jarvis", "text": line}, {"role": "user", "text": "ok"}])
    assert B._job_just_asked() is False


def test_plain_reminder_and_answered_pairs_still_pass(monkeypatch):
    monkeypatch.setattr(hub, "transcript", [{"role": "jarvis", "text": agents.ASK_LINE},
                                            {"role": "jarvis", "text": "Sir, a reminder: call mom."},
                                            {"role": "user", "text": "yes"}])
    assert B._job_just_asked() is False              # Changed in pass 17: a plain reminder ends the question too
    monkeypatch.setattr(hub, "transcript", [{"role": "jarvis", "text": agents.ASK_LINE},
                                            {"role": "jarvis", "text": agents.ASK_LINE},
                                            {"role": "user", "text": "yes"}, {"role": "jarvis", "text": B._JOB_ALLOWED},
                                            {"role": "user", "text": "yes"}])
    assert B._job_just_asked() is True


# 2. plurals whose singular ends in "e" still match
@pytest.mark.parametrize("q,note", [("houses", "house"), ("quizzes", "quiz"), ("prizes", "prize"),
                                    ("headaches", "headache"), ("classes", "class"), ("boxes", "box")])
def test_es_plurals_find_their_notes(tmp_path, monkeypatch, q, note):
    from jarvis import memory
    from jarvis import config as _c
    monkeypatch.setattr(_c, "MEMORY_FILE", tmp_path / "memory.json")
    memory.add(f"His {note} is important to him", "things")
    assert memory.context(q, require_match=True)


# 3. a routine is kept when a later step was only held back by the repeat guard
def test_routine_kept_after_repeat_guard(monkeypatch):
    from jarvis import learned
    monkeypatch.setattr(learned, "lookup", lambda text: [("get_time", {}), ("list_tasks", {})])
    forgot = []
    monkeypatch.setattr(learned, "_load", lambda: {learned._key("time and tasks"): {"steps": []}})
    monkeypatch.setattr(learned, "_save", lambda d: forgot.append(d))

    async def execute(name, args):
        if name == "list_tasks":
            return False, "Stopped: this exact action was already done in the last two minutes and did not get the"
        return True, "ok"
    monkeypatch.setattr(registry, "execute", execute)
    asyncio.run(learned.replay("time and tasks"))
    assert forgot == []


# 4. "add a task SAT" adds it
def test_task_named_with_a_short_day_word(monkeypatch):
    ran = []

    async def execute(name, args):
        ran.append(args["title"])
        return True, "ok"
    monkeypatch.setattr(registry, "execute", execute)
    asyncio.run(B.Brain._fast_path(_Spoken(), "add a task SAT"))
    assert ran == ["SAT"]


# 5. the menu's Stop All is said aloud, with how to resume
def test_menu_stop_all_is_announced(monkeypatch):
    events = []
    monkeypatch.setattr(agents, "stop_all", lambda: 0)
    monkeypatch.setattr(hub, "say", lambda *a, **k: None)
    monkeypatch.setattr(hub, "activity", lambda *a, **k: None)
    monkeypatch.setattr(hub, "emit", lambda kind, **k: events.append((kind, k.get("text"))))
    agents.stop_all_and_say()
    assert ("announce", agents.STOPPED_LINE) in events


# 6. a spoken switch that gave way still gets an answer
def test_switch_that_gave_way_is_answered(monkeypatch):
    from jarvis import ollama_brain

    def ready(start=False):
        hub.provider_switches += 1
        return True, ""
    monkeypatch.setattr(ollama_brain, "ollama_ready", ready)
    monkeypatch.setattr(hub, "provider", "cloud")
    s = _Spoken()
    asyncio.run(B.Brain._fast_path(s, "switch to the local model"))
    assert s.said and "cloud" in s.said[0].lower()
