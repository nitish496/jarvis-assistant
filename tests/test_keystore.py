"""Settings screen backend: keys written to .env safely, masked on the way out, order saved."""
import os

from jarvis import config, keystore


def _env(monkeypatch, tmp_path, text=""):
    f = tmp_path / ".env"
    f.write_text(text)
    monkeypatch.setattr(keystore, "ENV", f)
    return f


def test_set_key_writes_and_keeps_other_lines(monkeypatch, tmp_path):
    f = _env(monkeypatch, tmp_path, "# note\nGEMINI_API_KEY=old\nOTHER=1\n")
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    assert keystore.set_key("nvidia", "nvapi-abc1234")
    t = f.read_text()
    assert "# note" in t and "OTHER=1" in t and "NVIDIA_API_KEY=nvapi-abc1234" in t
    assert os.environ["NVIDIA_API_KEY"] == "nvapi-abc1234"
    assert oct(f.stat().st_mode)[-3:] == "600"
    monkeypatch.delenv("NVIDIA_API_KEY")


def test_replace_and_remove_key(monkeypatch, tmp_path):
    f = _env(monkeypatch, tmp_path, "GROQ_API_KEY=aaa\n")
    monkeypatch.setenv("GROQ_API_KEY", "aaa")
    keystore.set_key("groq", "bbb")
    assert f.read_text().count("GROQ_API_KEY") == 1 and "bbb" in f.read_text()
    keystore.set_key("groq", "")
    assert "GROQ_API_KEY" not in f.read_text() and "GROQ_API_KEY" not in os.environ


def test_unknown_provider_refused(monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path)
    assert keystore.set_key("nope", "x") is False


def test_status_never_returns_full_key(monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path)
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-supersecret9999")
    st = keystore.status()
    row = next(p for p in st["providers"] if p["id"] == "openrouter")
    assert row["set"] and row["hint"] == "…9999"
    assert "supersecret" not in str(st)


def test_chain_saved_and_used(monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path)
    for k in ("GROQ_API_KEY", "NVIDIA_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.setenv(k, "x")
    got = keystore.set_chain(["nvidia", "bogus", "openrouter", "nvidia"])
    assert got == ["nvidia", "openrouter"]
    assert config.cloud_chain()[:2] == ["nvidia", "openrouter"]
    monkeypatch.delenv("JARVIS_CHAIN", raising=False)


def test_ollama_url_normalised(monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path)
    old = config.OLLAMA_URL
    assert keystore.set_ollama("192.168.1.5:11434/") == "http://192.168.1.5:11434"
    assert config.OLLAMA_URL == "http://192.168.1.5:11434"
    config.OLLAMA_URL = old
    monkeypatch.delenv("JARVIS_OLLAMA_URL", raising=False)


def test_the_key_file_is_never_readable_by_others_even_while_saving(tmp_path, monkeypatch):
    """The new .env is swapped in already private: there is no moment where the keys sit in a world-readable file."""
    import os
    import pathlib
    import stat
    f = tmp_path / ".env"
    monkeypatch.setattr(keystore, "ENV", f)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)              # unset again after the test
    old_umask = os.umask(0o022)
    modes = []
    real = pathlib.Path.replace

    def spy(self, target):
        modes.append(stat.S_IMODE(os.stat(self).st_mode))
        return real(self, target)
    monkeypatch.setattr(pathlib.Path, "replace", spy)
    keystore.set_key("groq", "gsk-secret")
    (tmp_path / ".env.tmp").write_text("old")                      # a stale tmp with the default mode
    keystore.set_key("groq", "gsk-secret2")
    assert modes == [0o600, 0o600]
    os.umask(old_umask)
    assert stat.S_IMODE(os.stat(f).st_mode) == 0o600
