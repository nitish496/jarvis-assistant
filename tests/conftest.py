"""Test settings: no network voice, and plain canned replies (the persona has its own test)."""
import os

os.environ["JARVIS_TTS"] = "say"
os.environ["JARVIS_SIR"] = "0"
os.environ.setdefault("JARVIS_PROVIDER", "claude")

import tempfile
_tmp = tempfile.mkdtemp(prefix="jarvis-test-")
os.environ["JARVIS_MEMORY_FILE"] = os.path.join(_tmp, "memory.json")
os.environ["JARVIS_SETTINGS_FILE"] = os.path.join(_tmp, "settings.json")
os.environ["JARVIS_DATA_DIR"] = _tmp     # every store (actions, chats, prepared drafts, jobs, routines...) goes to the scratch folder


import pathlib

import pytest


@pytest.fixture(autouse=True)
def _never_touch_real_data(monkeypatch):
    """Tests write to a scratch folder, never to the real Application Support/Jarvis files: a test that built the
    morning card once marked real feature tips as shown, and test turns once landed in the real speed log."""
    scratch = pathlib.Path(_tmp)
    from jarvis import habits, reminders, timing
    monkeypatch.setattr(habits, "STATE", scratch / "habits.json")
    monkeypatch.setattr(timing, "FILE", scratch / "timings.jsonl")
    monkeypatch.setattr(reminders, "FILE", scratch / "reminders.json")
    from jarvis.tools import registry
    registry.RECENT_OK.clear()
    registry.LAST_TURN_OK.clear()
    registry._cut.update(now=False, last=False)
    try:
        from jarvis.tools import ideas
        monkeypatch.setattr(ideas, "FILE", scratch / "ideas.json")
    except ImportError:
        pass
