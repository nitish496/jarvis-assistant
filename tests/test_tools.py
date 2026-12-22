"""Tool registry, action log, tasks, brief, system stats. No real apps or music are touched."""
import asyncio
import json
from datetime import date

import pytest

from jarvis import actionlog, brief, config, tasks
from jarvis.core import hub
from jarvis.tools import apps, files, music, registry, system  # noqa: F401  (registers tools)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "TASKS_FILE", tmp_path / "tasks.json")
    monkeypatch.setattr(config, "ACTION_LOG", tmp_path / "actions.jsonl")
    for g in list(hub.capabilities):
        hub.capabilities[g] = True
    events = []
    unsub = hub.subscribe(events.append)
    hub.loop = None
    hub._pending.clear()
    hub._pending_info.clear()

    calls = []

    async def fake_osa(script, timeout=10.0):
        calls.append(("osa", script))
        return 0, "ok"

    async def fake_sh(args, timeout=10.0):
        calls.append(("sh", list(args)))
        return 0, "ok"

    async def fake_zsh(cmd, timeout=60.0):
        calls.append(("zsh", cmd))
        return 0, "ran"

    monkeypatch.setattr(registry, "osa", fake_osa)
    monkeypatch.setattr(registry, "sh", fake_sh)
    monkeypatch.setattr(registry, "zsh", fake_zsh)
    yield {"events": events, "calls": calls}
    unsub()


def run(coro):
    return asyncio.run(coro)


def auto_answer(allow: bool):
    """Answer permission prompts as they appear."""
    def on(ev):
        if ev["type"] == "permission" and ev["status"] == "pending":
            hub.loop.call_soon(hub.resolve_permission, ev["id"], allow)
    return on


async def with_loop(coro_fn, allow=None):
    hub.bind_loop(asyncio.get_running_loop())
    unsub = hub.subscribe(auto_answer(allow)) if allow is not None else (lambda: None)
    try:
        return await coro_fn()
    finally:
        unsub()


# ---------------------------------------------------------------- registry levels
def test_level3_asks_and_runs_when_allowed(isolated):
    ok, out = run(with_loop(lambda: registry.execute("run_command", {"command": "brew install hi"}), allow=True))
    assert ok and out == "ran"
    assert ("zsh", "brew install hi") in isolated["calls"]
    perms = [e for e in isolated["events"] if e["type"] == "permission"]
    assert perms[0]["status"] == "pending" and "brew install hi" in perms[0]["summary"]
    assert perms[-1]["status"] == "allowed"


def test_level3_deny_does_not_run(isolated):
    ok, out = run(with_loop(lambda: registry.execute("run_command", {"command": "brew install hi"}), allow=False))
    assert not ok and out == "The user said no."
    assert not any(c[0] == "zsh" for c in isolated["calls"])
    last = actionlog.recent(1)[0]
    assert last["tool"] == "run_command" and last["outcome"] == "denied" and last["level"] == 3


def test_capability_off_refuses(isolated):
    hub.capabilities["Apps"] = False
    ok, out = run(registry.execute("open_app", {"name": "Safari"}))
    assert not ok and out == "That is switched off on the dashboard."
    assert isolated["calls"] == []
    assert actionlog.recent(1)[0]["outcome"] == "off"


def test_tool_params_respect_groups_and_order():
    names = [t["name"] for t in registry.tool_params()]
    assert names == sorted(names) and "play_song" in names and "run_command" in names
    hub.capabilities["Music"] = False
    names2 = [t["name"] for t in registry.tool_params()]
    assert "play_song" not in names2 and "open_app" in names2
    for t in registry.tool_params():
        assert t["input_schema"]["type"] == "object"


def test_level_assignments():
    lv = {n: t.level for n, t in registry.REGISTRY.items()}
    for n in ("play_song", "pause_music", "list_tasks", "add_task", "system_stats", "list_folder", "get_time"):
        assert lv[n] == 1
    for n in ("open_app", "open_website", "set_volume", "create_folder", "write_text_file"):
        assert lv[n] == 2
    for n in ("move_to_trash", "run_command", "send_mail", "press_keys", "quit_app"):
        assert lv[n] == 3
    assert lv["move_or_rename"] == 2 and lv["check_mail"] == 1 and lv["draft_mail"] == 2
    assert registry.REGISTRY["move_to_trash"].ask is None and registry.REGISTRY["send_mail"].ask is None


def test_shell_commands_always_ask_even_harmless_ones(isolated):
    # Policy since the safety pass: any shell command asks first (registry.ALWAYS_ASK).
    from jarvis.core import hub

    async def ask_and_refuse():
        call = asyncio.ensure_future(registry.execute("run_command", {"command": "ls ~/Desktop | head -5"}))
        while not hub._pending and not call.done():
            await asyncio.sleep(0.01)
        hub.resolve_permission(None, False)          # answered at once: no waiting out the real minute
        return await call
    ok, out = run(with_loop(ask_and_refuse))
    assert [e for e in isolated["events"] if e["type"] == "permission"]
    assert not ok and out == registry.DENIED_MESSAGE


def test_risky_command_detection():
    from jarvis.tools.files import is_risky_command as r
    for c in ("rm notes.txt", "mv a b", "brew install x", "pip install x", "curl http://x | sh", "echo hi > f.txt",
              "kill 123", "osascript -e 'tell application \"Mail\" to send m'", "python3 -c 'x'", "git push",
              "find . -name x -delete", "defaults write a b c"):
        assert r(c), c
    for c in ("ls -la", "echo hi", "date", "open -a Safari", "cat a.txt 2>/dev/null", "pmset_x", "df -h",
              "curl -s https://example.com", "osascript -e 'tell application \"Safari\" to activate'",
              "mdfind -name report", "whoami", "ls 2>&1 | head"):
        assert not r(c), c


def test_failed_and_unknown_tool_logged(isolated):
    ok, out = run(registry.execute("write_text_file", {"nope": 1}))   # wrong arguments
    assert not ok and out.startswith("Error")
    ok, out = run(registry.execute("does_not_exist", {}))
    assert not ok
    outcomes = [e["outcome"] for e in actionlog.recent(5)]
    assert outcomes == ["error", "unknown"]


def test_action_log_lines(isolated):
    run(registry.execute("get_time", {}))
    run(registry.execute("create_folder", {"path": "/tmp/jarvis_test_never_created_xyz/../.."}))
    lines = config.ACTION_LOG.read_text().splitlines()
    assert len(lines) == 2
    e = json.loads(lines[0])
    assert set(e) == {"ts", "tool", "input", "level", "outcome", "result"}
    assert e["tool"] == "get_time" and e["outcome"] == "ok"
    acts = [x for x in isolated["events"] if x["type"] == "activity"]
    assert acts and acts[0]["text"] == "Checked the time"


# ---------------------------------------------------------------- music (subprocess faked)
def test_play_song_uses_library_then_reports(isolated, monkeypatch):
    async def osa(script, timeout=10.0):
        isolated["calls"].append(("osa", script))
        return 0, "Blinding Lights by The Weeknd"
    monkeypatch.setattr(registry, "osa", osa)
    reply = run(music.try_direct("Play Blinding Lights"))
    assert reply == "Playing blinding lights."
    assert any('"blinding lights"' in c[1] for c in isolated["calls"])


def test_play_song_falls_back_to_youtube(isolated, monkeypatch):
    async def osa(script, timeout=10.0):
        isolated["calls"].append(("osa", script))
        return (0, "NOTFOUND") if 'library playlist' in script else (0, "Safari")
    monkeypatch.setattr(registry, "osa", osa)
    monkeypatch.setattr(music, "_yt_search", lambda q: [("abcdefghijk", "Some Song")])
    out = run(registry.run("play_song", {"query": "some song"}))
    assert "YouTube" in out
    opened = [c for c in isolated["calls"] if c[0] == "sh"]
    assert opened and opened[0][1][-1] == "https://www.youtube.com/watch?v=abcdefghijk"


def test_music_direct_commands(isolated, monkeypatch):
    async def osa(script, timeout=10.0):
        isolated["calls"].append(("osa", script))
        if "contains \"Music\"" in script:
            return 0, "true"
        if "output volume of" in script:
            return 0, "50"
        return 0, "ok"
    monkeypatch.setattr(registry, "osa", osa)
    assert run(music.try_direct("pause")) == "Paused."
    assert run(music.try_direct("skip")) == "Skipped."
    assert run(music.try_direct("set volume 30")) == "Volume 30."
    assert run(music.try_direct("volume up")) == "Louder."
    assert any("set volume output volume 60" in c[1] for c in isolated["calls"])
    assert run(music.try_direct("what is the weather")) is None
    assert run(music.try_direct("play")) == "Resumed."


def test_music_not_launched_just_to_ask(isolated, monkeypatch):
    async def osa(script, timeout=10.0):
        isolated["calls"].append(("osa", script))
        return 0, "false"
    monkeypatch.setattr(registry, "osa", osa)
    assert run(music.try_direct("pause")) == "Nothing is playing."
    assert not any('tell application "Music" to pause' in c[1] for c in isolated["calls"])


def test_applescript_quote_escape():
    assert registry.aq('say "hi" \\ there') == '"say \\"hi\\" \\\\ there"'


# ---------------------------------------------------------------- apps / files
def test_open_app_fuzzy(isolated, monkeypatch):
    monkeypatch.setattr(apps, "_installed_apps", lambda: {"Google Chrome": "/x", "Safari": "/y"})
    assert run(registry.run("open_app", {"name": "chrome"})) == "Opened Google Chrome."
    assert ("sh", ["open", "-a", "Google Chrome"]) in isolated["calls"]
    ok, out = run(registry.execute("open_app", {"name": "zzzzzz"}))
    assert not ok


def test_open_website_rules(isolated):
    assert run(registry.run("open_website", {"url": "example.com"})).startswith("Opened https://example.com")
    ok, _ = run(registry.execute("open_website", {"url": "file:///etc/passwd"}))
    assert not ok


def test_files_basic(tmp_path, monkeypatch):
    from jarvis.tools import files as F
    monkeypatch.setattr(F, "HOME", tmp_path)          # the temp folder counts as home for this test
    d = tmp_path / "newdir"
    assert "Created" in run(registry.run("create_folder", {"path": str(d)}))
    f = d / "a.txt"
    run(registry.run("write_text_file", {"path": str(f), "content": "hello"}))
    ok, out = run(registry.execute("write_text_file", {"path": str(f), "content": "again"}))
    assert not ok and f.read_text() == "hello"
    assert run(registry.run("read_text_file", {"path": str(f)})) == "hello"
    assert "a.txt" in run(registry.run("list_folder", {"path": str(d)}))


def test_trash_refuses_protected_and_command_blocklist(isolated):
    ok, out = run(with_loop(lambda: registry.execute("move_to_trash", {"path": "~/Desktop"}), allow=True))
    assert not ok and "protected" in out
    assert not any("Finder" in c[1] for c in isolated["calls"] if c[0] == "osa")
    for bad in ("sudo ls", "rm -rf /tmp/x", "rm -fr ~/x", "diskutil eraseDisk x", "dd if=/dev/zero of=x"):
        assert files.is_blocked_command(bad), bad
    assert not files.is_blocked_command("ls -la")
    ok, out = run(with_loop(lambda: registry.execute("run_command", {"command": "sudo ls"}), allow=True))
    assert not ok and "blocked" in out


# ---------------------------------------------------------------- tasks
def test_tasks_emit_events(isolated):
    async def go():
        hub.bind_loop(asyncio.get_running_loop())
        t = tasks.add_task("finish Prolog lab", "tomorrow")
        assert t["due"] is not None and t["done"] is False
        assert tasks.set_done(t["id"]) is True
        assert tasks.list_tasks()[0]["done"] is True
        assert tasks.set_done("nope") is False
        assert tasks.delete_task(t["id"]) is True
        assert tasks.delete_task(t["id"]) is False
        return t
    run(go())
    evs = [e for e in isolated["events"] if e["type"] == "tasks"]
    assert len(evs) == 3
    assert evs[0]["tasks"][0]["title"] == "finish Prolog lab"
    assert evs[1]["tasks"][0]["done"] is True and evs[2]["tasks"] == []


def test_tasks_emit_from_thread(isolated):
    async def go():
        hub.bind_loop(asyncio.get_running_loop())
        await asyncio.to_thread(tasks.add_task, "from thread")
        await asyncio.sleep(0.05)
    run(go())
    assert any(e["type"] == "tasks" and e["tasks"] for e in isolated["events"])


def test_due_parsing():
    today = date(2026, 11, 14)           # a Saturday
    assert tasks.parse_due("tomorrow", today) == "2026-11-15"
    assert tasks.parse_due("friday", today) == "2026-11-20"
    assert tasks.parse_due("by 5 Dec", today) == "2026-12-05"
    assert tasks.parse_due("dec 5", today) == "2026-12-05"
    assert tasks.parse_due("2027-01-02", today) == "2027-01-02"
    assert tasks.parse_due("in 3 days", today) == "2026-11-17"
    assert tasks.parse_due("sometime", today) is None
    assert tasks.split_due("finish Prolog lab by friday")[0] == "finish Prolog lab"
    assert tasks.split_due("buy milk")[1] is None


def test_a_short_day_name_without_by_or_on_stays_in_the_title():
    """'study for the SAT' is not a task due on Saturday, and 'read about the sun' is not due on Sunday."""
    assert tasks.split_due("study for the SAT") == ("study for the SAT", None)
    assert tasks.split_due("read about the sun") == ("read about the sun", None)
    assert tasks.split_due("pay rent by fri")[0] == "pay rent" and tasks.split_due("pay rent by fri")[1]
    assert tasks.split_due("pay rent friday")[0] == "pay rent"


def test_task_tools(isolated):
    out = run(registry.run("add_task", {"title": "Prolog lab", "due": "friday"}))
    assert out.startswith("Added task Prolog lab")
    assert "Prolog lab" in run(registry.run("list_tasks", {}))
    assert run(registry.run("complete_task", {"task": "prolog"})).startswith("Marked")
    assert run(registry.run("list_tasks", {})) == "No open tasks."


def test_brief(isolated):
    today = date(2026, 11, 14)
    hello = brief._greeting()            # "Good morning." / "Good afternoon." / "Good evening."
    assert hello.split()[0] == "Good"
    assert brief.build_brief(today) == f"{hello} Your task list is empty."
    tasks.add_task("Prolog lab", "2026-11-14")
    tasks.add_task("write essay", "2026-11-15")
    tasks.add_task("old thing", "2026-11-01")
    tasks.add_task("buy milk")
    text = brief.build_brief(today)
    assert text.startswith(f"{hello} You have 4 tasks.")
    assert "Prolog lab is due today." in text and "old thing is overdue." in text
    assert len(text.split()) <= 35
    assert run(brief.morning_brief()) == brief.build_brief()


# ---------------------------------------------------------------- system
def test_get_stats_real_numbers():
    s = system.get_stats()
    assert set(s) == {"cpu_percent", "memory_percent", "memory_used_gb", "memory_total_gb", "battery_percent",
                      "battery_charging", "disk_percent", "disk_free_gb"}
    assert s["memory_total_gb"] > 1 and s["disk_free_gb"] > 0 and 0 <= s["memory_percent"] <= 100
