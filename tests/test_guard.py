"""Safety rules: file tools stay in the home folder and off secrets; sends and shell commands always ask."""
import asyncio
from pathlib import Path

import pytest

from jarvis.tools import files
from jarvis.tools.registry import ALWAYS_ASK, ToolError, REGISTRY
import jarvis.tools  # noqa: F401


def test_home_is_fine_outside_is_refused():
    assert files._p("~/Documents/notes.txt").name == "notes.txt"
    with pytest.raises(ToolError):
        files._p("/etc/hosts")
    with pytest.raises(ToolError):
        files._p("/Volumes/SomeDisk/x.txt")


def test_secret_folders_are_refused_even_inside_home():
    with pytest.raises(ToolError):
        files._p("~/.ssh/id_ed25519")
    with pytest.raises(ToolError):
        files._p("~/Library/Keychains/login.keychain-db")


def test_sends_and_shell_always_ask():
    for name in ("send_mail", "whatsapp_send", "instagram_send", "run_command", "move_to_trash"):
        assert name in ALWAYS_ASK and name in REGISTRY, name


def test_diagnostics_endpoint_answers(monkeypatch):
    from aiohttp.test_utils import TestClient, TestServer
    from jarvis import server as S
    async def go():
        async with TestClient(TestServer(S._make_app(), port=_test_port(monkeypatch))) as c:
            r = await c.get("/api/diagnostics")
            d = await r.json()
            assert r.status == 200 and "shortcuts" in d and "always_ask" in d and d["tools"] > 50
    asyncio.run(go())


def test_paying_taps_always_ask_and_ordinary_taps_do_not():
    t = REGISTRY["phone_tap"]
    assert t.must_ask({"text": "Place order"}) is True
    assert t.must_ask({"text": "Pay now"}) is True
    assert t.must_ask({"text": "Biryani"}) is False


def test_food_skill_forbids_card_details_and_unconfirmed_orders():
    from pathlib import Path
    text = (Path(__file__).resolve().parent.parent / "skills" / "order-food.md").read_text()
    assert "Never type card" in text and "Shall I place it" in text and "ONLY after he says yes" in text


def test_no_pretending_to_have_read_a_page():
    from pathlib import Path
    from jarvis import brain
    assert "did not open" in (Path(__file__).resolve().parent.parent / "persona.md").read_text()
    assert "Search snippets are not reviews" in brain.SYSTEM_PROMPT


def _test_port(monkeypatch) -> int:
    """The server only answers its own port (a guard against DNS rebinding), so the test server uses config.PORT."""
    import socket
    from jarvis import config
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    monkeypatch.setattr(config, "PORT", port)
    return port
