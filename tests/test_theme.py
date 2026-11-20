"""Accent colour: names and hex accepted, junk refused, saved, announced to open screens, set by voice tool."""
import asyncio

from jarvis import config, theme
from jarvis.core import hub


def test_resolve():
    assert theme.resolve("Violet") == "#a78bfa"
    assert theme.resolve("purple") == "#a78bfa"
    assert theme.resolve("#FF8800") == "#ff8800"
    assert theme.resolve("not a colour") is None
    assert theme.resolve("#12345") is None
    assert theme.resolve("red; background:url(x)") is None


def test_set_saves_and_announces(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "SETTINGS_FILE", tmp_path / "s.json")
    seen = []
    monkeypatch.setattr(hub, "emit_threadsafe", lambda t, **d: seen.append((t, d)))
    assert theme.current() == theme.DEFAULT
    assert theme.set_accent("rose") == "#fb7185"
    assert theme.current() == "#fb7185"
    assert seen == [("accent", {"hex": "#fb7185"})]
    assert theme.set_accent("zzz") is None and theme.current() == "#fb7185"


def test_voice_tool(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "SETTINGS_FILE", tmp_path / "s.json")
    monkeypatch.setattr(hub, "emit_threadsafe", lambda *a, **k: None)
    from jarvis.tools import about  # noqa: F401
    from jarvis.tools.registry import REGISTRY
    out = asyncio.run(REGISTRY["set_colour"].handler(colour="mint"))
    assert "mint" in out and theme.current() == "#5eead4"
    assert "do not know" in asyncio.run(REGISTRY["set_colour"].handler(colour="plaid"))
