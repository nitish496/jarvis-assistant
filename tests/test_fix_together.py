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
