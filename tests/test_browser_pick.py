"""open_website with a named browser must open that browser, and say so honestly when it is not in front."""
import asyncio

from jarvis.tools import apps, registry


def test_named_browser_opens_chrome_and_reports_front(monkeypatch):
    calls = []

    async def fake_sh(cmd, timeout=None):
        calls.append(cmd)
        return 0, ""

    monkeypatch.setattr(registry, "sh", fake_sh)
    monkeypatch.setattr(apps, "_front_app", lambda: "google chrome")
    monkeypatch.setattr(apps, "_match_app", lambda name: "Google Chrome" if "chrome" in name.lower() else None)
    out = asyncio.run(apps.open_website("https://portal.example.edu/vtop/login", browser="Chrome"))
    opens = [c for c in calls if c[0] != "osascript"]     # (first a look at the browser in front, for its tabs)
    assert opens and opens[0][:3] == ["open", "-a", "Google Chrome"]
    assert out == "Opened https://portal.example.edu/vtop/login in Google Chrome."


def test_named_browser_not_in_front_says_so(monkeypatch):
    async def fake_sh(cmd, timeout=None):
        return 0, ""

    monkeypatch.setattr(registry, "sh", fake_sh)
    monkeypatch.setattr(apps, "_front_app", lambda: "safari")
    monkeypatch.setattr(apps, "_match_app", lambda name: "Google Chrome")
    out = asyncio.run(apps.open_website("https://example.com", browser="chrome"))
    assert "but safari is in front" in out
