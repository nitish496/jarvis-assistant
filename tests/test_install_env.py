"""scripts/write_env.sh: .env appears whole, or not at all."""
import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def _copy(tmp_path):
    (tmp_path / "scripts").mkdir()
    shutil.copy(REPO / "scripts" / "write_env.sh", tmp_path / "scripts" / "write_env.sh")
    shutil.copy(REPO / ".env.example", tmp_path / ".env.example")
    return tmp_path / "scripts" / "write_env.sh"


def test_answers_land_in_env_readable_only_by_him(tmp_path):
    script = _copy(tmp_path)
    r = subprocess.run(["bash", str(script)], input="Asha\nsk-ant-xyz$&\\1\n", text=True, capture_output=True)
    assert r.returncode == 0, r.stderr
    env = (tmp_path / ".env").read_text()
    assert "ANTHROPIC_API_KEY=sk-ant-xyz$&\\1\n" in env
    assert "JARVIS_USER_NAME=Asha" in env
    assert oct((tmp_path / ".env").stat().st_mode & 0o777) == "0o600"
    assert not list(tmp_path.glob(".env.??????"))


def test_stopping_at_a_question_leaves_nothing_so_the_next_run_asks_again(tmp_path):
    script = _copy(tmp_path)
    p = subprocess.Popen(["bash", str(script)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True)
    p.stdin.write("Asha\n")
    p.stdin.flush()
    time.sleep(0.5)                              # waiting at the key question
    p.send_signal(signal.SIGINT)
    p.wait(timeout=5)
    assert not (tmp_path / ".env").exists()      # rerun is not skipped
    assert not list(tmp_path.glob(".env.*[!e]")) # and no half-written copy with the key


def test_temporary_env_copies_are_never_committed():
    r = subprocess.run(["git", "check-ignore", "-q", ".env.Ab12Cd"], cwd=REPO)
    assert r.returncode == 0
    r = subprocess.run(["git", "check-ignore", "-q", ".env.example"], cwd=REPO)
    assert r.returncode == 1
