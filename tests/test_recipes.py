"""Learned recipes: saved as skill files, said in full the first times, then only a hint."""
from jarvis import recipes


def test_recipe_is_saved_as_a_skill_file(tmp_path, monkeypatch):
    monkeypatch.setattr(recipes, "DIR", tmp_path)
    slug = recipes.save("Make a video", "Make a short video in the Claude Code workflow", ["Open Claude", "Pick the chat", "Send it"])
    text = (tmp_path / f"{slug}.md").read_text()
    assert text.startswith(f"# {slug}: Make a short video")
    assert "1. Open Claude" in text and "3. Send it" in text


def test_full_explanation_first_then_a_hint(tmp_path, monkeypatch):
    monkeypatch.setattr(recipes, "DIR", tmp_path)
    for _ in range(recipes.TELL_TIMES):
        assert recipes.tell_fully("video") is True
        recipes.bump("video")
    assert recipes.tell_fully("video") is False


def test_feedback_is_saved_locally(tmp_path, monkeypatch):
    import asyncio, json
    from aiohttp.test_utils import TestClient, TestServer
    from jarvis import config
    from jarvis import server as S
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)

    async def go():
        app = S._make_app()
        async with TestClient(TestServer(app, port=_test_port(monkeypatch))) as c:
            r = await c.post("/api/feedback", json={"text": "the mic dot stays on"})
            assert (await r.json())["ok"] is True
            r = await c.post("/api/feedback", json={"text": "   "})
            assert r.status == 400
    asyncio.run(go())
    rows = [json.loads(l) for l in (tmp_path / "feedback.jsonl").read_text().splitlines()]
    assert rows[-1]["text"] == "the mic dot stays on"


def test_symbols_are_not_steps_and_nothing_is_saved_for_them(tmp_path, monkeypatch):
    import asyncio

    import pytest
    from jarvis.tools import recipe_tools
    monkeypatch.setattr(recipes, "DIR", tmp_path)
    assert recipes.real_steps(["[", "]", "ok", "open the app", " ", None]) == ["open the app"]
    with pytest.raises(ValueError):
        recipes.save("junk", "no description", ["[", "]"])
    assert list(tmp_path.glob("*.md")) == []
    with pytest.raises(Exception):
        asyncio.run(recipe_tools.save_recipe("junk", "x", ["[", "]"]))
    assert list(tmp_path.glob("*.md")) == []
    name = recipes.save("good one", "d", ["[", "open the app", "click save"])
    assert "1. open the app" in (tmp_path / f"{name}.md").read_text() and "[" not in (tmp_path / f"{name}.md").read_text()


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
