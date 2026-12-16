"""scripts/write_env.sh: .env appears whole, or not at all."""
import os
import shutil
import signal
import subprocess
import sys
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


def _voice_script(tmp_path):
    (tmp_path / "scripts").mkdir(exist_ok=True)
    shutil.copy(REPO / "scripts" / "get_voice.sh", tmp_path / "scripts" / "get_voice.sh")
    return tmp_path / "scripts" / "get_voice.sh"


def test_a_voice_download_that_does_not_match_its_checksum_is_thrown_away(tmp_path):
    script = _voice_script(tmp_path)
    src = tmp_path / "src"
    src.mkdir()
    (src / "kokoro-v1.0.onnx").write_bytes(b"not the model")
    r = subprocess.run(["bash", str(script)], capture_output=True, text=True,
                       env={**os.environ, "JARVIS_VOICE_URL": f"file://{src}"})
    assert r.returncode != 0 and "checksum" in r.stderr
    d = tmp_path / "models" / "kokoro"
    assert not (d / "kokoro-v1.0.onnx").exists() and not list(d.glob("*.part"))


def test_voice_files_already_in_place_are_not_downloaded_again(tmp_path, monkeypatch):
    """With the right files there, nothing is fetched (the address given here does not exist)."""
    script = _voice_script(tmp_path)
    d = tmp_path / "models" / "kokoro"
    d.mkdir(parents=True)
    fake = tmp_path / "fakebin"
    fake.mkdir()
    # Stand-in checksum tool: says every file is the expected one.
    (fake / "shasum").write_text("#!/bin/bash\ncase \"$3\" in *.onnx) echo 7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5 x;;"
                                 " *) echo bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d x;; esac\n")
    (fake / "shasum").chmod(0o755)
    (d / "kokoro-v1.0.onnx").write_bytes(b"m")
    (d / "voices-v1.0.bin").write_bytes(b"v")
    r = subprocess.run(["bash", str(script)], capture_output=True, text=True,
                       env={**os.environ, "PATH": f"{fake}:{os.environ['PATH']}", "JARVIS_VOICE_URL": "file:///nowhere"})
    assert r.returncode == 0 and r.stdout.count("already there") == 2


def test_the_release_archive_needs_a_changelog_entry_and_has_no_secrets(tmp_path):
    """scripts/release.sh builds from the last commit: tracked files only, so no .env; it stops without a changelog entry."""
    repo = tmp_path / "r"
    shutil.copytree(REPO, repo, ignore=shutil.ignore_patterns(".venv", "models", "dist", "__pycache__", ".git"))
    (repo / ".env").write_text("ANTHROPIC_API_KEY=sk-secret\n")
    git = lambda *a: subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True)
    git("init", "-q")
    git("-c", "user.email=t@t", "-c", "user.name=t", "add", "-A")
    git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "x")
    v = (repo / "VERSION").read_text().strip()
    r = subprocess.run(["bash", "scripts/release.sh", "--no-tests"], cwd=repo, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    import tarfile
    names = tarfile.open(repo / "dist" / f"jarvis-{v}.tar.gz").getnames()
    assert f"jarvis-{v}/scripts/install.sh" in names and not any(n.endswith("/.env") for n in names)
    assert "Install" in (repo / "dist" / "release-notes.md").read_text()
    (repo / "VERSION").write_text("9.9.9\n")
    git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qam", "bump")
    r = subprocess.run(["bash", "scripts/release.sh", "--no-tests"], cwd=repo, capture_output=True, text=True)
    assert r.returncode != 0 and "CHANGELOG" in r.stderr


def test_the_version_is_the_one_in_the_version_file():
    import jarvis
    assert jarvis.__version__ == (REPO / "VERSION").read_text().strip()
    r = subprocess.run([sys.executable, "-m", "jarvis.app", "--version"], cwd=REPO, capture_output=True, text=True)
    assert r.stdout.strip() == f"Jarvis {jarvis.__version__}"
