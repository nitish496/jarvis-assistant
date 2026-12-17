"""Tests for the bugs found by the eighteenth code-review pass. Each was written to fail before its fix."""
import asyncio
import datetime as dt

import pytest

from jarvis import brain as B
from jarvis.core import answer_of, hub, unclear_answer


class _Spoken:
    def __init__(self):
        self.said = []

    async def _reply_short(self, text):
        self.said.append(text)


# 1. common spoken yeses to a question are yeses
@pytest.mark.parametrize("text", ["okay sounds good", "yes correct", "yeah that works", "yes perfect", "ok cool"])
def test_affirmations_are_yeses(text):
    assert answer_of(text) is True


# 2. netwatch's own switch does not count as his: his slower switch still goes through
def test_netwatch_switch_is_not_counted(monkeypatch):
    from jarvis import settings
    monkeypatch.setattr(settings, "put", lambda k, v: None)
    host = object.__new__(B.BrainHost)
    host.mode = "cloud"
    host.label = lambda: "m"
    host._chain = lambda: ["x"]
    host._get = lambda name: None
    before = hub.provider_switches
    host.switch("local", False, ready=(True, ""))       # netwatch, while he waits on Ollama
    assert hub.provider_switches == before


# 3. "absolutely not" and the like are a no
@pytest.mark.parametrize("text", ["absolutely not", "definitely not", "of course not", "certainly not",
                                  "absolutely not thanks"])
def test_strong_refusals(text):
    assert answer_of(text) is False


def test_strong_refusal_with_a_yes_is_unclear():
    assert answer_of("absolutely not, go ahead") is None


# 4. "ok go ahead jarvis" is a yes; "ok thank you sir" still closes a chat
def test_ok_with_jarvis_and_a_real_yes():
    assert answer_of("ok go ahead jarvis") is True
    assert answer_of("okay jarvis do it") is True
    assert answer_of("ok thank you sir") is None and answer_of("ok jarvis") is None and answer_of("ok thanks") is None
    assert unclear_answer("ok thank you sir")


# 5. "add a task to my list" with nothing after it asks what the task is
def test_add_task_to_my_list_alone_asks(monkeypatch):
    from jarvis.tools import registry
    added = []

    async def execute(name, args):
        added.append(args)
        return True, "ok"
    monkeypatch.setattr(registry, "execute", execute)
    s = _Spoken()
    asyncio.run(B.Brain._fast_path(s, "add a task to my list"))
    assert added == [] and s.said == ["What should the task say, sir?"]


# 6. "for" before a date splits it off only when a task is left, not from "Thanks for today"
def test_for_date_keeps_short_titles(monkeypatch):
    from jarvis import tasks

    class D(dt.date):
        @classmethod
        def today(cls):
            return dt.date(2026, 12, 17)
    monkeypatch.setattr(tasks, "date", D)
    assert tasks.split_due("Thanks for today") == ("Thanks for today", None)
    assert tasks.split_due("Pray for sunday") == ("Pray for sunday", None)
    assert tasks.split_due("finish the essay for monday") == ("finish the essay", "2026-12-21")


# 7. no unused reminder prefixes left
def test_no_unused_spoken_prefixes():
    from jarvis import reminders
    assert not hasattr(reminders, "SPOKEN_PREFIXES")
