"""Keeping tabs on a Claude Code session, with a fake desktop-app session file and log."""
import json

from jarvis import claudewatch as cw


def _setup(tmp_path, turns=5):
    sessions, projects = tmp_path / "sessions" / "a" / "b", tmp_path / "projects"
    sessions.mkdir(parents=True)
    meta = {"title": "Script and animation workflow", "cwd": "/Users/x/Desktop/animated shorts",
            "cliSessionId": "abc", "completedTurns": turns, "lastActivityAt": 1, "isArchived": False}
    (sessions / "local_1.json").write_text(json.dumps(meta))
    log = projects / "-Users-x-Desktop-animated-shorts" / "abc.jsonl"
    log.parent.mkdir(parents=True)
    log.write_text(json.dumps({"type": "user", "message": {"content": "old"}}) + "\n")
    return sessions / "local_1.json", meta, log


def _add(log, *entries):
    with log.open("a") as f:
        for e in entries:
            f.write(json.dumps(e) + "\n")


def test_watch_reports_steps_then_the_finished_turn(tmp_path, monkeypatch):
    mf, meta, log = _setup(tmp_path)
    monkeypatch.setattr(cw, "SESSIONS", tmp_path / "sessions")
    monkeypatch.setattr(cw, "PROJECTS", tmp_path / "projects")
    monkeypatch.setattr(cw, "find_session", lambda t, root=None: (mf, json.loads(mf.read_text())))
    monkeypatch.setattr(cw, "log_path", lambda m, projects=None: log)
    seen = []
    monkeypatch.setattr(cw._hub, "activity", lambda text, kind="info", *a, **k: seen.append(text))
    w = cw.Watch("script and animation", "the video")
    assert w.baseline() and w.turns0 == 5
    _add(log, {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "name": "Bash", "input": {"description": "Render chunk 1"}}]}})
    assert w.poll() == "" and w.steps == ["Render chunk 1"] and "Render chunk 1" in seen[-1]
    _add(log, {"type": "assistant", "message": {"content": [
        {"type": "text", "text": "Here are three templates. Which one do you want, A, B or C?"}]}},
         {"type": "system", "subtype": "stop_hook_summary"})
    meta["completedTurns"] = 6
    mf.write_text(json.dumps(meta))
    line = w.poll()
    assert line.startswith("Sir, Claude Code is waiting for you on the video") and "A, B or C?" in line
    assert w.state == "asking" and "waiting for his answer" in w.status()
    assert w.poll() == ""                                    # said once


def test_finds_session_by_title(tmp_path):
    mf, meta, log = _setup(tmp_path)
    hit = cw.find_session("script AND animation", root=tmp_path / "sessions")
    assert hit and hit[1]["cliSessionId"] == "abc"
    assert cw.log_path(hit[1], projects=tmp_path / "projects") == log
    assert cw.find_session("nothing like it", root=tmp_path / "sessions") is None


def test_make_a_video_phrases():
    from jarvis.brain import _VIDEO
    for t in ("make a video", "Jarvis, make me a video.", "can you make a video for me", "make a video please"):
        assert _VIDEO.match(t), t
    assert _VIDEO.match("make a short about the moon").group(1) == "about the moon"
    for t in ("make video calls", "make a short call to mom", "make a shortcut"):
        assert not _VIDEO.match(t), t


def test_context_fraction_reads_the_last_answer(tmp_path, monkeypatch):
    mf, meta, log = _setup(tmp_path)
    monkeypatch.setattr(cw, "CONTEXT_WINDOW", 1000)
    _add(log, {"type": "assistant", "message": {"usage": {"input_tokens": 100, "cache_read_input_tokens": 200,
                                                          "cache_creation_input_tokens": 50}}})
    _add(log, {"type": "assistant", "message": {"usage": {"input_tokens": 2, "cache_read_input_tokens": 390,
                                                          "cache_creation_input_tokens": 8}}})
    assert abs(cw.context_fraction(meta, projects=tmp_path / "projects") - 0.40) < 1e-9


def test_a_turn_that_ends_without_new_words_does_not_repeat_the_old_question(tmp_path, monkeypatch):
    mf, meta, log = _setup(tmp_path)
    monkeypatch.setattr(cw, "find_session", lambda t, root=None: (mf, json.loads(mf.read_text())))
    monkeypatch.setattr(cw, "log_path", lambda m, projects=None: log)
    monkeypatch.setattr(cw._hub, "activity", lambda *a, **k: None)
    w = cw.Watch("script and animation", "the video")
    assert w.baseline()
    _add(log, {"type": "assistant", "message": {"content": [{"type": "text", "text": "Which one, A or B?"}]}})
    meta["completedTurns"] = 6
    mf.write_text(json.dumps(meta))
    assert "It asks: Which one, A or B?" in w.poll()
    # He answered; the next turn only runs steps and ends without saying anything new.
    _add(log, {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "name": "Bash", "input": {"description": "Render it"}}]}})
    meta["completedTurns"] = 7
    mf.write_text(json.dumps(meta))
    line = w.poll()
    assert line == "Sir, Claude Code has stopped working on the video." and w.state == "paused"
    assert "A or B" in w.status()                           # its last words are still there when asked
