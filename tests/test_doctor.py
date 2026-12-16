"""The setup check says what is missing and how to fix it, and changes nothing."""
import os

import pytest

from jarvis import config, doctor


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(config, "KOKORO_DIR", tmp_path / "models" / "kokoro")
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    for k in list(os.environ):
        if k.endswith("_API_KEY") or "_API_KEY_" in k:
            monkeypatch.delenv(k)
    return tmp_path


def _status(checks, word):
    return next((s, fix) for s, what, fix in checks if word in what)


def test_a_fresh_folder_is_told_to_run_the_installer(home):
    checks = doctor.run(mac=False)
    assert _status(checks, ".env")[0] == doctor.FIX and "install.sh" in _status(checks, ".env")[1]
    assert _status(checks, "AI key")[0] == doctor.FIX
    assert _status(checks, "voice")[0] == doctor.NOTE and "get_voice.sh" in _status(checks, "voice")[1]
    assert "to fix" in doctor.render(checks)


def test_a_ready_setup_says_ready(home, monkeypatch):
    env = home / ".env"
    env.write_text("ANTHROPIC_API_KEY=sk-test\n")
    env.chmod(0o600)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    (home / "models" / "kokoro").mkdir(parents=True)
    for f in ("kokoro-v1.0.onnx", "voices-v1.0.bin"):
        (home / "models" / "kokoro" / f).write_bytes(b"x")
    monkeypatch.setattr(doctor, "_port", lambda: (doctor.OK, "port", ""))
    monkeypatch.setattr(doctor, "_python", lambda: (doctor.OK, "Python", ""))
    checks = doctor.run(mac=False)
    assert all(s == doctor.OK for s, _, _ in checks), checks
    assert doctor.render(checks).endswith("Ready.")
    assert not any(p.name == ".doctor-probe" for p in (home / "data").iterdir())


def test_a_settings_file_others_can_read_must_be_fixed(home, monkeypatch):
    env = home / ".env"
    env.write_text("ANTHROPIC_API_KEY=sk-test\n")
    env.chmod(0o644)
    s, fix = _status(doctor.run(mac=False), ".env")
    assert s == doctor.FIX and "chmod 600" in fix


def test_only_another_server_key_is_a_note_not_a_fix(home, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    assert _status(doctor.run(mac=False), "Anthropic")[0] == doctor.NOTE


def test_the_exit_code_is_1_when_something_must_be_fixed(home, monkeypatch, capsys):
    assert doctor.main([]) == 1
    assert "setup check" in capsys.readouterr().out


def test_a_rejected_key_is_reported_online(home, monkeypatch):
    import anthropic
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-bad")

    class AuthenticationError(Exception):
        pass

    class Client:
        def __init__(self, **k):
            self.models = self

        def list(self, **k):
            raise AuthenticationError("bad key")
    monkeypatch.setattr(anthropic, "Anthropic", Client)
    s, fix = _status(doctor.run(mac=False, online=True), "Anthropic rejected")
    assert s == doctor.FIX and "console" in fix


def test_keys_from_the_environment_need_no_env_file(home, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    assert _status(doctor.run(mac=False), ".env")[0] == doctor.NOTE
