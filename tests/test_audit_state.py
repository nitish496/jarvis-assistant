"""Audit fixes in the state group: tasks, memory cap, glow restart, action log cap, dashboard guards."""
import asyncio
import io
import json
import time
import types

import pytest

from jarvis import actionlog, config, glow_control, memory, tasks


def test_find_task_ambiguous_returns_none(monkeypatch):
    lst = [{"id": "a", "title": "lab report", "done": False}, {"id": "b", "title": "lab safety", "done": False}]
    monkeypatch.setattr(tasks, "list_tasks", lambda: lst)
    assert tasks.find_task("lab") is None
    assert tasks.find_task("report")["id"] == "a"
    assert tasks.find_task("lab safety")["id"] == "b"


def test_memory_cap_keeps_pinned(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MEMORY_FILE", tmp_path / "memory.json")
    now = time.time()
    notes = [memory._note(f"fact number {i}", now=now - 1000 + i) for i in range(memory.MAX_NOTES + 20)]
    notes[0]["pinned"] = True
    notes[1]["kind"] = "identity"
    memory._write(notes)
    saved = json.loads((tmp_path / "memory.json").read_text())["notes"]
    texts = [n["text"] for n in saved]
    assert len(saved) == memory.MAX_NOTES
    assert "fact number 0" in texts and "fact number 1" in texts


def test_warm_restarts_after_child_exited(tmp_path, monkeypatch):
    monkeypatch.setattr(glow_control, "FLAG", tmp_path / "on")
    monkeypatch.setattr(glow_control, "PID", tmp_path / "pid")
    (tmp_path / "pid").write_text("1")                       # os.kill(1, 0) would "succeed"/EPERM-like
    monkeypatch.setattr(glow_control, "_alive", lambda: (tmp_path / "pid").exists())  # a zombie passes the pid check while the file is there
    dead = types.SimpleNamespace(poll=lambda: 0)
    monkeypatch.setattr(glow_control, "_proc", dead)
    started = []
    monkeypatch.setattr(glow_control.subprocess, "Popen", lambda *a, **k: started.append(1) or "new")
    glow_control.warm()
    assert started == [1] and glow_control._proc == "new"
    assert not (tmp_path / "pid").exists()
    monkeypatch.setattr(glow_control, "_proc", None)


def test_actionlog_is_capped(tmp_path, monkeypatch):
    log = tmp_path / "actions.jsonl"
    monkeypatch.setattr(config, "ACTION_LOG", log)
    monkeypatch.setattr(actionlog, "MAX_BYTES", 4000)
    for i in range(200):
        actionlog.log("t", {"i": i}, 0, "ok", "x" * 50)
    assert log.stat().st_size <= 4000 + 400
    last = json.loads(log.read_text().splitlines()[-1])
    assert last["input"]["i"] == 199
    for line in log.read_text().splitlines():
        json.loads(line)                                      # no cut lines


def test_swap_voice_uses_hub(monkeypatch):
    from jarvis import app as app_mod
    from jarvis.core import hub
    from jarvis.voice import controller
    seen = []
    monkeypatch.setattr(controller, "make_speaker", lambda h: seen.append(h) or "NEW")
    old = types.SimpleNamespace(stop=lambda: None)
    obj = types.SimpleNamespace(voice=types.SimpleNamespace(speaker=old))
    app_mod.JarvisApp._swap_voice(obj)
    assert seen == [hub] and obj.voice.speaker == "NEW"


def test_dashboard_today_is_local():
    js = (config.ROOT / "jarvis" / "web" / "app.js").read_text()
    assert "toISOString().slice(0, 10)" not in js.split("function setTasks")[1].split("}")[0]


def test_every_store_lives_in_the_data_folder():
    """Each file Jarvis keeps goes under config.DATA_DIR (a scratch folder in tests). Some were fixed to
    ~/Library/Application Support/Jarvis, so the test run wrote fake chats into his real chat history and fake
    pages into the list of tabs the real Jarvis later closes."""
    import importlib
    import pathlib

    from jarvis import away, chatlog, config, mailwatch, reminders, tabs
    fresh = importlib.reload(reminders)                    # its file is swapped for a scratch one by conftest
    for p in (away.STATE, chatlog.DIR, mailwatch.SEEN, tabs.FILE, fresh.FILE):
        assert config.DATA_DIR in pathlib.Path(p).parents, p
