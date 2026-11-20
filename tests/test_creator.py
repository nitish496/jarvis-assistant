import asyncio

import pytest

from jarvis.tools import creator


def test_estimate_counts_words_in_any_script():
    assert creator.estimate("one two three four five") == (5, 2)
    n, _ = creator.estimate("ఒక రాజు ఉండేవాడు అతను చాలా మంచివాడు")
    assert n == 6
    assert creator.estimate("") == (0, 0)


def test_verdicts():
    assert "Right in the window" in creator.verdict(62, 160)
    assert "Too short" in creator.verdict(40, 104) and "39 more words" in creator.verdict(40, 104)
    assert "Too long by about 10 seconds" in creator.verdict(80, 208)
    assert "no words" in creator.verdict(0, 0)


def test_tool_uses_given_text_then_clipboard(monkeypatch):
    words = " ".join(["word"] * 156)                      # 60 seconds
    assert "156 words, about 60 seconds spoken. Right in the window." in asyncio.run(creator.script_length(words))

    async def fake_clip():
        return "from the clipboard " * 10
    monkeypatch.setattr(creator, "_clipboard", fake_clip)
    assert "30 words" in asyncio.run(creator.script_length(""))

    async def empty():
        return "  "
    monkeypatch.setattr(creator, "_clipboard", empty)
    with pytest.raises(Exception):
        asyncio.run(creator.script_length(""))


def test_offline_brain_is_offered_it():
    from jarvis import tools  # noqa: F401
    from jarvis.ollama_brain import pick_tools
    from jarvis.tools import registry
    all_tools = [{"name": t.name, "description": t.description} for t in registry.REGISTRY.values()]
    assert "script_length" in [t["name"] for t in pick_tools("how long is this script", all_tools)]
