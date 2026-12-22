"""What only shows once the separate fixes meet: damaged files in every store, and an honest line at the local switch."""
import asyncio
import json

import pytest

from jarvis import approvals, away, config, jobs, memory, prepared, settings


@pytest.mark.parametrize("where,read,empty", [
    ((config, "MEMORY_FILE"), memory._load, []), ((jobs, "JOBS_FILE"), jobs._load, []),
    ((prepared, "FILE"), prepared._load, []), ((config, "SETTINGS_FILE"), lambda: settings.get("brain", "none"), "none"),
    ((away, "STATE"), lambda: away._load().get("drafts", []), []), ((approvals, "FILE"), approvals._load, {})])
def test_a_damaged_file_is_kept_aside(tmp_path, monkeypatch, where, read, empty):
    f = tmp_path / "x.json"
    f.write_text('[{"id": 1, "text": "precious"')
    monkeypatch.setattr(*where, f)
    assert read() == empty
    assert not f.exists() and "precious" in (tmp_path / "x.json.bad").read_text()


def test_a_first_version_memory_file_is_not_called_damaged(tmp_path, monkeypatch):
    f = tmp_path / "memory.json"
    f.write_text(json.dumps(["He likes tea."]))
    monkeypatch.setattr(config, "MEMORY_FILE", f)
    assert [n["text"] for n in memory._load()] == ["He likes tea."] and f.exists()


def test_the_local_switch_does_not_promise_too_much(tmp_path, monkeypatch):
    from jarvis import agents
    from jarvis.brain import BrainHost
    monkeypatch.setattr(config, "SETTINGS_FILE", tmp_path / "s.json")
    monkeypatch.setattr(agents, "_tasks", {})

    async def go():
        host = BrainHost()
        host.mode = "cloud"
        quiet = host.switch("local", ready=(True, ""))[2]
        host.switch("cloud")
        agents._tasks["j"] = asyncio.ensure_future(asyncio.sleep(5))
        busy = host.switch("local", ready=(True, ""))[2]
        agents._tasks["j"].cancel()
        return quiet, busy
    quiet, busy = asyncio.run(go())
    assert "Nothing I think about leaves this Mac" in quiet
    assert "still finishes on the cloud" in busy and "Nothing I think about" not in busy


def test_gemini_answers_more_than_one_question(monkeypatch):
    """Its history holds the library's own message objects, not dicts: every question after the first used to fail."""
    types = pytest.importorskip("google.genai").types
    from jarvis.gemini_brain import GeminiBrain
    b = GeminiBrain(client=object(), speak=lambda t: None)
    n = []

    async def chunks(_c):
        n.append(len(b._contents()))
        said = types.Content(role="model", parts=[types.Part(text=f"Answer {len(n)}.")])
        yield types.GenerateContentResponse(candidates=[types.Candidate(finish_reason="STOP", content=said)])
    monkeypatch.setattr(b, "_chunks", chunks)

    async def go():
        out = []
        for i in range(3):
            b._parts = []
            await b._chat(f"question {i}")
            out.append(" ".join(b._parts).strip())
        return out
    assert asyncio.run(go()) == ["Answer 1.", "Answer 2.", "Answer 3."] and n == [1, 3, 5]


def test_a_second_reminder_waits_when_he_starts_talking(tmp_path, monkeypatch):
    import datetime as dt
    import types
    from jarvis import reminders
    monkeypatch.setattr(reminders, "FILE", tmp_path / "r.json")
    said = []
    hub = types.SimpleNamespace(quiet=True, user_speaking=False, activity=lambda *a: None, emit=lambda *a, **k: None,
                                say=lambda who, line: said.append(line))

    async def notify(_line):
        hub.user_speaking = len(said) == 1
        return True
    monkeypatch.setattr(reminders, "notify_mac", notify)
    for t in ("one", "two"):
        reminders.add(t, dt.datetime.now() - dt.timedelta(seconds=1))
    assert asyncio.run(reminders.fire_due(hub)) == 1 and len(reminders.due()) == 1
    hub.user_speaking = False
    assert asyncio.run(reminders.fire_due(hub)) == 1 and len(said) == 2 and not reminders.due()


def test_marks_of_two_semesters_are_two_facts(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MEMORY_FILE", tmp_path / "m.json")
    for t in ("He got 85 marks in semester 1 maths", "He got 85 marks in semester 2 maths"):
        assert memory.add(t)
    assert len(memory.facts()) == 2
    memory.add("He is in semester 2 of his degree")
    memory.add("He is in semester 3 of his degree")
    assert [f for f in memory.facts() if "degree" in f] == ["He is in semester 3 of his degree"]


def test_a_memory_file_that_cannot_be_read_is_never_taken_for_empty(tmp_path, monkeypatch):
    import errno
    import pathlib
    f = tmp_path / "memory.json"
    f.write_text(json.dumps({"notes": [{"text": "He likes tea."}]}))
    monkeypatch.setattr(config, "MEMORY_FILE", f)

    def short(*_a, **_k):
        raise OSError(errno.EMFILE, "Too many open files")
    with monkeypatch.context() as m:
        m.setattr(pathlib.Path, "read_text", short)
        m.setattr(pathlib.Path, "read_bytes", short)
        with pytest.raises(OSError):
            memory.add("He likes coffee in the morning.")
    assert "He likes tea." in f.read_text()
