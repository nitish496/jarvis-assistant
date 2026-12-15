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
    monkeypatch.setattr(hub, "say", lambda who, text, final=True: spoken.append(text) if final else None)
    monkeypatch.setattr(hub, "activity", lambda *a, **k: None)

    async def go():
        hub.bind_loop(asyncio.get_running_loop())
        h = B.BrainHost(); h.attach(); h.mode = "cloud"
        await h.handle("mute", "typed")
        await h.handle("close safari", "typed")
        await h.handle("close the tab", "typed")
    asyncio.run(go())
    assert calls == [("set_mute", {"muted": True}), ("quit_app", {"name": "safari"})]
    assert model == ["close the tab"]          # the tab question is the only one that reached the model


def test_a_worked_request_is_learned_and_replayed_without_the_model(tmp_path, monkeypatch):
    from jarvis import learned
    monkeypatch.setattr(learned, "FILE", tmp_path / "learned.json")
    steps = [("set_volume", {"level": 30}, True)]
    assert learned.learn("turn the sound down to thirty please", steps) is True
    assert learned.lookup("turn the sound down to thirty") == [["set_volume", {"level": 30}]]


def test_risky_or_contextual_requests_are_never_learned(tmp_path, monkeypatch):
    from jarvis import learned
    monkeypatch.setattr(learned, "FILE", tmp_path / "learned.json")
    assert learned.learn("close that tab", [("quit_app", {"name": "safari"}, True)]) is False        # context word
    assert learned.learn("send the mail to dean", [("send_mail", {"to": "x"}, True)]) is False      # asks first
    assert learned.learn("mute", [("set_mute", {"muted": True}, False)]) is False                  # failed step
    assert learned.learn("open the thing", []) is False


def test_replay_runs_the_saved_steps_and_forget_removes_them(tmp_path, monkeypatch):
    from jarvis import learned
    monkeypatch.setattr(learned, "FILE", tmp_path / "learned.json")
    learned.learn("set the mood music volume", [("set_volume", {"level": 20}, True)])
    ran = []
    async def fake_execute(name, inp=None):
        ran.append((name, inp)); return True, "Volume is 20."
    monkeypatch.setattr(registry, "execute", fake_execute)
    assert asyncio.run(learned.replay("set the mood music volume")) == "Volume is 20."
    assert ran == [("set_volume", {"level": 20})]
    assert learned.forget("forget how to set the mood music volume") is True
    assert learned.lookup("set the mood music volume") is None


def test_a_request_answered_with_a_worked_out_date_is_not_learned(tmp_path, monkeypatch):
    """'Remind me to call mom tomorrow' became due 2026-12-16 09:00: said again next week, a replay would set the
    reminder in the past (and it would go off at once). Such steps are left to the model every time."""
    import asyncio

    from jarvis import learned
    from jarvis.tools import registry
    monkeypatch.setattr(learned, "FILE", tmp_path / "learned.json")
    steps = [("add_reminder", {"title": "Call mom", "due": "2026-12-16 09:00"}, True)]
    assert learned.learn("remind me to call mom tomorrow", steps) is False
    assert learned.learn("add task pay rent", [("add_task", {"title": "Pay rent", "due": "2026-12-18"}, True)]) is False
    assert learned.learn("add task pay rent friday", [("add_task", {"title": "Pay rent", "due": "friday"}, True)]) is True
    # one learned before this rule existed is not replayed either
    learned._save({"remind me to call mom tomorrow": {"steps": [["add_reminder", steps[0][1]]], "used": 0}})
    ran = []

    async def fake(name, inp=None):
        ran.append(name)
        return True, "ok"
    monkeypatch.setattr(registry, "execute", fake)
    assert asyncio.run(learned.replay("remind me to call mom tomorrow")) is None and ran == []
