import asyncio
import re
import sys
import types

import pytest

from jarvis.tools import ax, media_control, statusbar


def run(c):
    return asyncio.run(c)


# ---- ax ----
def test_utf16_chunks_never_split_pairs_and_respect_limit():
    text = "ab\U0001F600cd\U0001F600ef" * 5
    chunks = ax._utf16_chunks(text, 20)
    assert "".join(chunks) == text
    for c in chunks:
        assert len(c.encode("utf-16-le")) // 2 <= 20


def test_type_unicode_passes_utf16_length(monkeypatch):
    calls = []
    q = types.SimpleNamespace(
        CGEventCreateKeyboardEvent=lambda *a: object(),
        CGEventKeyboardSetUnicodeString=lambda ev, n, s: calls.append((n, s)),
        CGEventPost=lambda *a: None, kCGHIDEventTap=0)
    monkeypatch.setitem(sys.modules, "Quartz", q)
    monkeypatch.setattr(ax.time, "sleep", lambda s: None)
    assert ax.type_unicode("a\U0001F600b", chunk=20)
    assert calls and all(n == len(s.encode("utf-16-le")) // 2 for n, s in calls)
    assert calls[0][0] == 4


def _fake_editable(monkeypatch, title):
    boxes = [types.SimpleNamespace(name="top", y=10, desc="Search"), types.SimpleNamespace(name="low", y=500, desc="Ask anything")]
    win = types.SimpleNamespace(kids=boxes, title=title)

    def attr(el, name):
        if el is win:
            return {"AXTitle": title}.get(name)
        if el in boxes:
            return {"AXRole": "AXTextField", "AXDescription": el.desc}.get(name)
        if name == "AXFocusedWindow":
            return win
        return None
    monkeypatch.setattr(ax, "_attr", attr)
    monkeypatch.setattr(ax, "_app_element", lambda pid: object())
    monkeypatch.setattr(ax, "_children", lambda el: list(getattr(el, "kids", [])))
    monkeypatch.setattr(ax, "center", lambda el: (0, el.y))
    monkeypatch.setattr(ax, "_hint_names_window", lambda w, p, win_: ax._norm(title) and any(x in ax._norm(title) for x in w))
    return boxes


def test_find_editable_hint_matching_nothing_returns_none(monkeypatch):
    _fake_editable(monkeypatch, "Some Other Page")
    assert ax.find_editable("ChatGPT", pid=1) is None


def test_find_editable_hint_matching_window_falls_back_to_lowest(monkeypatch):
    boxes = _fake_editable(monkeypatch, "ChatGPT - Chrome")
    assert ax.find_editable("ChatGPT", pid=1) is boxes[1]


def test_find_editable_matching_box_wins(monkeypatch):
    boxes = _fake_editable(monkeypatch, "Other")
    assert ax.find_editable("search", pid=1) is boxes[0]


# ---- media_control ----
def test_chrome_pause_uses_execute_javascript(monkeypatch):
    seen = []

    async def osa(script, timeout=10):
        seen.append(script)
        return 0, "2"
    monkeypatch.setattr(media_control.registry, "osa", osa)
    assert run(media_control.pause_all_browser_media("Google Chrome")) == 2
    assert "execute t javascript" in seen[0] and "do JavaScript" not in seen[0]
    run(media_control.pause_all_browser_media("Safari"))
    assert "do JavaScript" in seen[1]


def test_stop_media_not_success_if_music_resumed(monkeypatch):
    states = iter(["playing", "playing", "playing", "playing", "playing"])
    last = {"v": "playing"}

    async def music():
        last["v"] = next(states, "playing")
        return last["v"]
    sources = iter([["Safari"], ["Safari"], []])

    async def src():
        return next(sources, [])

    async def osa(*a, **k):
        return 0, ""

    async def pause_browser(app):
        return 1
    monkeypatch.setattr(media_control, "_music_app_state", music)
    monkeypatch.setattr(media_control, "playing_sources", src)
    monkeypatch.setattr(media_control.registry, "osa", osa)
    monkeypatch.setattr(media_control, "pause_all_browser_media", pause_browser)
    monkeypatch.setattr(media_control, "_press_play_pause", lambda: None)
    with pytest.raises(media_control.ToolError):
        run(media_control.stop_media())


# ---- statusbar ----
def test_helper_regex_matches_cached():
    assert statusbar._HELPER.search("Foo (cached)")
    assert not statusbar._HELPER.search("Foo")


@pytest.mark.parametrize("name,kind", [
    ("clock", "clock"), ("the time", "clock"), ("date and time", "clock"), ("battery", "battery"),
    ("volume", "sound"), ("sound", "sound"), ("wifi", "wifi"), ("bluetooth", "bluetooth"),
    ("Time Machine", None), ("Software Update", None), ("Audio Hijack", None), ("Power Manager", None),
])
def test_which(name, kind):
    assert statusbar._which(name) == kind


def test_press_extra_rescans_on_miss(monkeypatch):
    scans = []
    item = object()

    def scan():
        scans.append(1)
        return [("Docker", 1, item)]
    monkeypatch.setattr(statusbar, "_scan_extras", scan)
    monkeypatch.setattr(statusbar, "_item_names", lambda app, it: [app.lower()])
    monkeypatch.setattr(statusbar.ax, "press", lambda it: it is item)
    import time
    monkeypatch.setattr(statusbar, "_EXTRAS", (time.time(), [("Other", 2, object())]))
    assert run(statusbar.press_extra("docker")) is True
    assert len(scans) == 1


def test_wifi_device_found_and_used(monkeypatch):
    calls = []

    async def sh(args, timeout=10):
        calls.append(args)
        if "-listallhardwareports" in args:
            return 0, "Hardware Port: Ethernet\nDevice: en0\n\nHardware Port: Wi-Fi\nDevice: en1\nEthernet Address: x\n"
        return 0, "Wi-Fi Power (en1): On"
    monkeypatch.setattr(statusbar.registry, "sh", sh)
    monkeypatch.setattr(statusbar, "_WIFI_DEV", [])
    assert run(statusbar._wifi_on()) is True
    assert calls[-1] == ["networksetup", "-getairportpower", "en1"]
