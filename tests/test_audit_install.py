"""Install and failure-mode gaps found in the install audit: what someone who did not write Jarvis runs into."""
import argparse
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import httpx2
import pytest

from jarvis import config, doctor
from jarvis.tools import android
from jarvis.tools.registry import ToolError

REPO = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------- settings a person typed
def test_a_blank_or_mistyped_number_does_not_stop_jarvis_starting(tmp_path):
    env = {**os.environ, "JARVIS_PORT": "", "JARVIS_MAIL_WATCH": "off", "JARVIS_DATA_DIR": str(tmp_path)}
    r = subprocess.run([sys.executable, "-c", "from jarvis import config; print(config.PORT, config.MAIL_WATCH, "
                        "config.BAD_SETTINGS)"], cwd=REPO, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert r.stdout.startswith("8765 20.0 ") and "JARVIS_MAIL_WATCH" in r.stdout and "JARVIS_PORT" not in r.stdout


def test_doctor_names_a_mistyped_number(monkeypatch):
    monkeypatch.setattr(config, "BAD_SETTINGS", ["JARVIS_MAIL_WATCH"], raising=False)
    assert any("JARVIS_MAIL_WATCH" in what for _, what, _ in doctor.run(mac=False))


def test_doctor_flags_a_key_with_text_after_it(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-abc   (free key at ...)")
    got = [(s, what) for s, what, _ in doctor.run(mac=False) if "ANTHROPIC_API_KEY" in what]
    assert got and got[0][0] == doctor.FIX and "sk-ant" not in got[0][1]


def test_uncommenting_a_line_of_the_example_settings_gives_a_clean_value():
    for line in (REPO / ".env.example").read_text().splitlines():
        m = re.match(r"#?\s*([A-Z][A-Z0-9_]+)=(.*)$", line)
        if m:
            assert not re.search(r"\s", m[2].strip() and m[2]), f"text after the value of {m[1]}"
            assert "(" not in m[2], f"a note on the same line as {m[1]}"


# ---------------------------------------------------------------- the installer
def _installer(tmp_path, answers: str):
    (tmp_path / "scripts").mkdir()
    shutil.copy(REPO / "scripts" / "write_env.sh", tmp_path / "scripts" / "write_env.sh")
    shutil.copy(REPO / ".env.example", tmp_path / ".env.example")
    r = subprocess.run(["bash", str(tmp_path / "scripts" / "write_env.sh")], input=answers, text=True,
                       capture_output=True)
    assert r.returncode == 0, r.stderr
    return (tmp_path / ".env").read_text()


def test_someone_with_only_a_gemini_key_is_asked_for_it(tmp_path):
    env = _installer(tmp_path, "Asha\n\nAIza-test\n")
    assert "GEMINI_API_KEY=AIza-test\n" in env and "ANTHROPIC_API_KEY=\n" in env


def test_an_apple_silicon_mac_too_old_for_the_speech_packages_is_told_so(tmp_path):
    """onnxruntime and mlx publish Apple Silicon builds for macOS 14 and up only."""
    shutil.copytree(REPO / "scripts", tmp_path / "scripts")
    fake = tmp_path / "bin"
    fake.mkdir()
    for name, body in {"uname": '[ "$1" = -s ] && echo Darwin || echo arm64', "sysctl": "echo 1",
                       "sw_vers": "echo 13.6.1", "uv": "echo uv was run >&2; exit 9"}.items():
        (fake / name).write_text(f"#!/bin/bash\n{body}\n")
        (fake / name).chmod(0o755)
    r = subprocess.run(["bash", str(tmp_path / "scripts" / "install.sh")], capture_output=True, text=True,
                       env={**os.environ, "PATH": f"{fake}:{os.environ['PATH']}"}, stdin=subprocess.DEVNULL)
    assert r.returncode == 1 and "macOS 14" in r.stdout and "uv was run" not in r.stderr


# ---------------------------------------------------------------- things that are missing or stuck
def test_without_adb_the_phone_tools_say_how_to_get_it(monkeypatch):
    monkeypatch.setattr(android, "ADB", "/nonexistent/adb")
    with pytest.raises(ToolError, match="android-platform-tools"):
        asyncio.run(android.phone_status())


def test_a_phone_that_stops_answering_does_not_hang_the_screen_picture(tmp_path, monkeypatch):
    adb = tmp_path / "adb"
    adb.write_text('#!/bin/bash\n[ "$1" = devices ] && { printf "List\\nabc\\tdevice\\n"; exit 0; }\nexec sleep 3\n')
    adb.chmod(0o755)
    monkeypatch.setattr(android, "ADB", str(adb))
    monkeypatch.setattr(android, "SHOT_SECONDS", 0.3, raising=False)
    with pytest.raises(ToolError, match="did not answer"):
        asyncio.run(android.phone_screenshot_to_look())


# ---------------------------------------------------------------- what he hears when Claude refuses
def _api_error(cls, status: int, message: str):
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    return cls(message, response=httpx2.Response(status, request=request), body=None)


@pytest.mark.parametrize("cls,status,message,said", [
    ("BadRequestError", 400, "Your credit balance is too low to access the Anthropic API.", "credit"),
    ("NotFoundError", 404, "model: claude-typo", "JARVIS_MODEL"),
    ("PermissionDeniedError", 403, "forbidden", "key"),
])
def test_an_account_problem_is_named_aloud(monkeypatch, cls, status, message, said):
    import anthropic

    from jarvis import brain
    heard = []

    async def reply(self, line):
        heard.append(line)
    monkeypatch.setattr(brain.Brain, "_reply_short", reply)
    b = brain.Brain.__new__(brain.Brain)
    asyncio.run(b._explain_error(_api_error(getattr(anthropic, cls), status, message)))
    assert said in heard[0]


# ---------------------------------------------------------------- the dashboard's port taken by something else
@pytest.mark.parametrize("server_up,opened", [(True, 1), (False, 0)])
def test_another_programs_page_is_never_opened_as_the_dashboard(monkeypatch, server_up, opened):
    from jarvis import app as app_mod
    a = app_mod.JarvisApp(argparse.Namespace(open=True, no_brief=True, no_voice=True))
    windows = []

    async def parts():
        a.started["server"] = server_up
        a._stop_async.set()

    async def done():
        pass
    monkeypatch.setattr(a, "_start_parts", parts)
    monkeypatch.setattr(a, "_shutdown", done)
    monkeypatch.setattr(a, "_start_notch", lambda: windows.append("notch") if not server_up else None)
    monkeypatch.setattr(a, "open_window", lambda: windows.append("window"))
    from jarvis import recipes
    monkeypatch.setattr(recipes, "move_old", lambda: 0)
    asyncio.run(a.run())
    assert len(windows) == opened


def test_the_menu_bar_does_not_open_it_either_and_he_is_told(monkeypatch):
    from jarvis import app as app_mod
    from jarvis import window
    from jarvis.core import hub
    a = app_mod.JarvisApp(argparse.Namespace(open=False, no_brief=True, no_voice=True))
    windows, said = [], []
    monkeypatch.setattr(window, "open_window", lambda *x: windows.append(1))
    a.started["server"] = False
    a.open_window()                                          # Open Dashboard in the menu bar
    assert not windows
    monkeypatch.setattr(hub, "emit", lambda type, **d: said.append(d.get("text", "")) if type == "announce" else None)
    a._no_dashboard(hub)
    assert "port" in said[0]
    a.started["server"] = True
    a.open_window()
    assert windows == [1]


@pytest.mark.parametrize("bad", ["oops", {"title": "x", "at": 1}, {"id": "b2", "at": 1},
                                 {"id": "b3", "title": "x", "at": "noon"}])
def test_one_damaged_reminder_does_not_break_the_others(tmp_path, monkeypatch, bad):
    from jarvis import reminders
    monkeypatch.setattr(reminders, "FILE", tmp_path / "reminders.json")
    good = {"id": "a1", "title": "take the pill", "at": 1, "done": False}
    reminders.FILE.write_text(json.dumps([bad, good]))
    assert [x["id"] for x in reminders.due()] == ["a1"]
    reminders.mark_done(["a1"])
    assert reminders.due() == []
