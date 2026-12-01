"""Arrange windows and search by content: the parts that can be checked without a screen or Spotlight."""
import asyncio

from jarvis.tools import windows
from jarvis.tools.registry import ToolError


def test_unknown_layout_is_reported_not_guessed(monkeypatch):
    monkeypatch.setattr(windows, "_place", lambda app, where: True)
    try:
        asyncio.run(windows.arrange_windows([{"app": "Chrome", "where": "sideways"}]))
        raise AssertionError("expected ToolError")
    except ToolError as e:
        assert "sideways" in str(e)


def test_left_and_right_placed(monkeypatch):
    calls = []
    monkeypatch.setattr(windows, "_place", lambda app, where: calls.append((app, where)) or True)
    out = asyncio.run(windows.arrange_windows([{"app": "Spotify", "where": "left"}, {"app": "Chrome", "where": "right"}]))
    assert calls == [("Spotify", "left"), ("Chrome", "right")] and out.startswith("Arranged Spotify left, Chrome right")


def test_content_search_keeps_only_paths(monkeypatch):
    async def fake_sh(args, timeout=15):
        return 0, "2026 log line\n/Users/x/Desktop/trip.txt\n/Users/x/Documents/notes.md"
    monkeypatch.setattr(windows.registry, "sh", fake_sh)
    out = asyncio.run(windows.search_content("tokyo"))
    assert "trip.txt" in out and "notes.md" in out and "log line" not in out
