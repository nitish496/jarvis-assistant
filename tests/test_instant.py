"""Instant commands: routed without the model, run through the gate, never for a tab or a window."""
import asyncio

import pytest

from jarvis import brain as B
from jarvis import instant
from jarvis.core import hub
from jarvis.tools import registry


@pytest.mark.parametrize("text,kind,tool", [
    ("set the volume to 30", "volume", "set_volume"), ("volume up", "volume", "set_volume"),
    ("mute", "mute", "set_mute"), ("unmute", "mute", "set_mute"),
    ("set a timer for 5 minutes", "timer", "set_timer"), ("take a screenshot", "screenshot", "take_screenshot"),
    ("turn on dark mode", "dark", "toggle_dark_mode"), ("turn on wifi", "wifi", "status_item"),
    ("close safari", "close", "quit_app"), ("quit spotify", "close", "quit_app"),
])
def test_common_commands_are_routed(text, kind, tool):
    r = instant.route(text)
    assert r is not None and r.kind == kind and r.tool == tool


def test_sums_are_answered_directly():
    assert instant.route("what is 16 times 5").answer == "16 times 5 is 80."
    assert instant.route("what is twelve plus three").answer.endswith("is 15.")
    assert instant.route("what is 7 divided by 0") is None          # never a guess


@pytest.mark.parametrize("text", ["close the tab", "close this window", "close it", "close all windows",
                                  "close the other thing I opened", "get rid of that browser thing",
                                  "close safari after you send that mail", "set the volume to 150"])
def test_anything_unclear_goes_to_the_model(text):
    assert instant.route(text) is None


def test_brain_runs_the_action_through_the_registry_and_skips_the_model(monkeypatch):
    calls, model = [], []

    async def fake_execute(name, inp=None):
        calls.append((name, inp))
        return True, "Done."
    monkeypatch.setattr(registry, "execute", fake_execute)
    spoken = []

    async def fake_chat(self, text):
        model.append(text)
    monkeypatch.setattr(B.Brain, "_chat", fake_chat)
    hub.say = lambda who, text, final=True: spoken.append(text) if final else None
    hub.activity = lambda *a, **k: None

    async def go():
        hub.bind_loop(asyncio.get_running_loop())
        h = B.BrainHost(); h.attach(); h.mode = "cloud"
        await h.handle("mute", "typed")
        await h.handle("close safari", "typed")
        await h.handle("close the tab", "typed")
    asyncio.run(go())
    assert calls == [("set_mute", {"muted": True}), ("quit_app", {"name": "safari"})]
    assert model == ["close the tab"]          # the tab question is the only one that reached the model
