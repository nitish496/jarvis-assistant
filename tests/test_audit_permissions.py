"""File permission gaps found in the install audit: private files read without a question, and private folders
moved out to where nothing protects them."""
import asyncio

import pytest

from jarvis import config
from jarvis.core import hub
from jarvis.tools import apps, files, registry
from jarvis.tools.registry import ToolError


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path.resolve() / "home"
    (h / "Desktop").mkdir(parents=True)
    (h / "Documents").mkdir()
    monkeypatch.setattr(files, "HOME", h)
    monkeypatch.setattr(config, "DATA_DIR", h / "Library" / "Application Support" / "Jarvis")
    registry._recent.clear()
    return h


def _answer(monkeypatch, yes: bool) -> list:
    asked = []

    async def ask(summary, tool="", timeout=60.0, detail=""):
        asked.append(summary)
        return yes
    monkeypatch.setattr(hub, "ask_permission", ask)
    return asked


def _put(path, text="SECRET=1"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def _read(path):
    return asyncio.run(registry.execute("read_text_file", {"path": str(path)}))


@pytest.mark.parametrize("name", [".zshrc", ".zsh_history", ".config/rclone/rclone.conf",
                                  "Library/Application Support/SomeApp/session.json"])
def test_reading_a_private_file_asks_first(home, monkeypatch, name):
    asked = _answer(monkeypatch, False)
    ok, out = _read(_put(home / name))
    assert asked and not ok and "SECRET" not in out


def test_a_private_file_he_allows_is_read(home, monkeypatch):
    asked = _answer(monkeypatch, True)
    ok, out = _read(_put(home / ".zshrc", "alias ll='ls -l'"))
    assert asked and ok and "alias ll" in out


def test_a_visible_link_to_a_private_file_asks_too(home, monkeypatch):
    asked = _answer(monkeypatch, False)
    (home / "Desktop" / "notes.txt").symlink_to(_put(home / ".zshrc"))
    ok, out = _read(home / "Desktop" / "notes.txt")
    assert asked and not ok and "SECRET" not in out


def test_the_handler_alone_does_not_read_a_private_file(home):
    with pytest.raises(ToolError):
        asyncio.run(files.read_text_file(str(_put(home / ".zshrc"))))


def test_ordinary_and_attached_files_are_read_without_a_question(home, monkeypatch):
    asked = _answer(monkeypatch, False)
    for f in (_put(home / "Documents" / "a.txt", "hello"),
              _put(config.DATA_DIR / "uploads" / "b.txt", "hello")):
        assert _read(f) == (True, "hello")
    assert not asked


@pytest.mark.parametrize("name", [".config", ".zshrc", "Library/Application Support/SomeApp"])
def test_private_folders_cannot_be_moved_out_and_then_read(home, name):
    """~/.config holds tool logins; once on the Desktop none of the path rules would cover it."""
    src = home / name
    if name == ".zshrc":
        _put(src)
    else:
        _put(src / "token.yml")
    with pytest.raises(ToolError):
        asyncio.run(files.move_or_rename(str(src), str(home / "Desktop" / "moved")))
    assert src.exists() and not (home / "Desktop" / "moved").exists()


def test_attached_files_and_visible_links_can_still_be_moved(home):
    attached = _put(config.DATA_DIR / "uploads" / "b.txt", "hello")
    asyncio.run(files.move_or_rename(str(attached), str(home / "Desktop" / "b.txt")))
    assert (home / "Desktop" / "b.txt").read_text() == "hello"
    link = home / "Desktop" / "link"
    link.symlink_to(_put(home / "Library" / "x" / "y.txt"))
    asyncio.run(files.move_or_rename(str(link), str(home / "Documents" / "link")))
    assert (home / "Documents" / "link").is_symlink() and (home / "Library" / "x" / "y.txt").exists()


def _claude_app(monkeypatch) -> list:
    sent = []

    async def send(**inp):
        sent.append(inp)
        return "Sent to the Claude app."
    monkeypatch.setattr(registry.REGISTRY["ask_claude_app"], "handler", send)
    return sent


@pytest.mark.parametrize("yes", [False, True])
def test_messaging_the_claude_app_asks_first(monkeypatch, yes):
    registry._recent.clear()
    asked, sent = _answer(monkeypatch, yes), _claude_app(monkeypatch)
    ok, _ = asyncio.run(registry.execute("ask_claude_app", {"text": "delete the build folder", "code": True}))
    assert len(asked) == 1 and "delete the build folder" in asked[0]
    assert ok is yes and len(sent) == int(yes)


def test_the_claude_app_question_is_never_learned_away():
    assert "ask_claude_app" in registry.ALWAYS_ASK


@pytest.mark.parametrize("keys", ["return", "cmd+return"])
def test_return_in_the_claude_app_asks_like_any_chat(monkeypatch, keys):
    monkeypatch.setattr(apps, "_chat_page", lambda app: False)
    assert apps._keys_risky("claude", keys)
