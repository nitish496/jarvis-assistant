"""Audit fixes in registry.py, screen.py and apps.py. No real apps, screen or network."""
import asyncio
import os
import re

import pytest

from jarvis.tools import apps, registry, screen
from jarvis.tools.registry import Tool, ToolError


def run(coro):
    return asyncio.run(coro)


async def _noop(**kw):
    return "ok"


def test_level2_ask_is_consulted():
    t = Tool("t", "d", {}, "Apps", 2, _noop, ask=lambda i: bool(i.get("send")))
    assert t.must_ask({"send": True}) is True
    assert t.must_ask({}) is False
    assert Tool("t", "d", {}, "Apps", 2, _noop).must_ask({}) is False


def test_real_tools_ask_when_risky():
    assert registry.REGISTRY["type_into_box"].must_ask({"send": True})
    assert not registry.REGISTRY["type_into_box"].must_ask({"text": "x"})


def test_click_risky_uses_exact_text_too():
    t = registry.REGISTRY["click_on_screen"]
    assert t.must_ask({"target": "the button bottom right", "exact_text": "Delete"})
    assert not t.must_ask({"target": "the Cancel button", "exact_text": "Cancel"})
    assert "Delete" in t.describe({"target": "the button", "exact_text": "Delete"})


def test_match_app_empty(monkeypatch):
    monkeypatch.setattr(apps, "_installed_apps", lambda: {"Zed": "/Applications/Zed.app"})
    assert apps._match_app("") is None
    assert apps._match_app("   ") is None
    assert apps._match_app("zed") == "Zed"


def test_press_keys_unknown_modifier(monkeypatch):
    called = []

    async def fake_guard():
        called.append(1)
        return "notes"
    monkeypatch.setattr(apps, "_guard_front", fake_guard)
    with pytest.raises(ToolError):
        run(apps.press_keys("fn+delete"))
    assert not called


def test_paste_text_restores_clipboard_exactly_and_on_error(monkeypatch):
    clip = {"data": b"  keep me \n"}

    async def get():
        return clip["data"]

    async def set_(d):
        clip["data"] = d
    seen = []

    async def osa(script, timeout=10.0):
        seen.append(clip["data"])
        raise asyncio.CancelledError()
    monkeypatch.setattr(apps, "_clip_get", get)
    monkeypatch.setattr(apps, "_clip_set", set_)
    monkeypatch.setattr(registry, "osa", osa)
    with pytest.raises(asyncio.CancelledError):
        run(apps.paste_text("hello"))
    assert seen == [b"hello"]
    assert clip["data"] == b"  keep me \n"


def test_temp_names_unique(monkeypatch):
    paths = []

    async def sh(args, timeout=10.0):
        paths.append(args[-1])
        open(args[-1], "wb").close()
        return 0, ""
    monkeypatch.setattr(registry, "sh", sh)

    async def two():
        return await asyncio.gather(screen._capture(), screen._capture())
    a, b = run(two())
    try:
        assert a != b
    finally:
        screen._rm(a, b)


def test_locate_survives_failed_sips(monkeypatch):
    async def cap():
        return "/tmp/jarvis_test_full.jpg"
    open("/tmp/jarvis_test_full.jpg", "wb").write(b"x")

    async def sh(args, timeout=10.0):
        if "--out" in args:
            return 1, "fail"                     # resize fails
        return 1, "fail"                         # size read fails
    async def vision(image, prompt, sharp=False):
        assert image == b"x"                     # fell back to the full shot
        return "{}"
    monkeypatch.setattr(screen, "_capture", cap)
    monkeypatch.setattr(registry, "sh", sh)
    monkeypatch.setattr(screen, "_vision", vision)
    monkeypatch.setattr(screen, "_box", lambda s: (0.5, 0.25, "Send"))
    monkeypatch.setattr(screen, "_screen_size", lambda: (1000.0, 800.0))
    x, y, label = run(screen.locate("send"))
    assert (x, y, label) == (500.0, 200.0, "Send")
    assert not os.path.exists("/tmp/jarvis_test_full.jpg")
