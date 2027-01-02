"""Test settings: no network voice, and plain canned replies (the persona has its own test)."""
import os

os.environ["JARVIS_TTS"] = "say"
os.environ["JARVIS_SIR"] = "0"
os.environ["JARVIS_LIGHT"] = "off"       # the same on every machine the tests run on; test_light.py sets its own
os.environ.setdefault("JARVIS_PROVIDER", "claude")

import tempfile
_tmp = tempfile.mkdtemp(prefix="jarvis-test-")
os.environ["JARVIS_MEMORY_FILE"] = os.path.join(_tmp, "memory.json")
os.environ["JARVIS_SETTINGS_FILE"] = os.path.join(_tmp, "settings.json")
os.environ["JARVIS_DATA_DIR"] = _tmp     # every store (actions, chats, prepared drafts, jobs, routines...) goes to the scratch folder


import pathlib

import pytest


@pytest.fixture(autouse=True)
def _never_touch_real_data(monkeypatch, tmp_path_factory):
    """Tests write to a scratch folder, never to the real Application Support/Jarvis files: a test that built the
    morning card once marked real feature tips as shown, and test turns once landed in the real speed log."""
    scratch = pathlib.Path(_tmp)
    from jarvis import habits, jobs, prepared, reminders, timing
    from jarvis.core import hub
    # Its own for each test, in whatever order they run: a draft or a job one test left behind changed what another
    # counted, and a Jarvis left "speaking" or with a question open kept a job of the next test waiting for ever.
    own = tmp_path_factory.mktemp("own")
    monkeypatch.setattr(prepared, "FILE", own / "prepared.json")
    monkeypatch.setattr(jobs, "JOBS_FILE", own / "jobs.json")
    monkeypatch.setattr(hub, "state", "idle")
    monkeypatch.setattr(hub, "provider", "cloud")   # a switch to local left behind would block every Gemini path
    hub._pending.clear()
    jobs.resume_all()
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
