"""Browser page tools and pointing: checked with fake page answers (no real browser needed)."""
import asyncio
import json

from jarvis.tools import browser, pointing
from jarvis.tools.registry import ToolError


def _fake_page(answer):
    async def run_js(js):
        return answer(js) if callable(answer) else answer
    return run_js


def test_page_text_and_controls_are_read(monkeypatch):
    monkeypatch.setattr(browser, "_run_js", _fake_page(lambda js: json.dumps(
        [{"i": 1, "tag": "button", "label": "Save", "kind": "control"}]) if "getBoundingClientRect" in js else json.dumps(
        {"title": "Notes", "url": "https://x.test", "text": "Hello there"})))
    assert "Hello there" in asyncio.run(browser.browser_page())
    assert "1. control button: Save" in asyncio.run(browser.browser_controls())


def test_click_missing_control_says_so(monkeypatch):
    monkeypatch.setattr(browser, "_run_js", _fake_page("missing"))
    try:
        asyncio.run(browser.browser_click("Buy now"))
        raise AssertionError("expected ToolError")
    except ToolError as e:
        assert "Buy now" in str(e)


def test_click_found_control_reports_it(monkeypatch):
    monkeypatch.setattr(browser, "_run_js", _fake_page("clicked"))
    assert asyncio.run(browser.browser_click("Learn more")) == "Clicked Learn more."


def test_type_without_a_box_is_reported(monkeypatch):
    monkeypatch.setattr(browser, "_run_js", _fake_page("nobox"))
    try:
        asyncio.run(browser.browser_type("hi"))
        raise AssertionError("expected ToolError")
    except ToolError as e:
        assert "box" in str(e)


def test_point_at_writes_the_spot(monkeypatch, tmp_path):
    monkeypatch.setattr(pointing, "POINTER", tmp_path / "pointer.json")

    class FakeAx:
        @staticmethod
        def find_control(name):
            return object()

        @staticmethod
        def center(el):
            return (120.0, 40.0)
    import jarvis.tools.ax as ax
    monkeypatch.setattr(ax, "find_control", FakeAx.find_control)
    monkeypatch.setattr(ax, "center", FakeAx.center)
    out = asyncio.run(pointing.point_at("Night Shift"))
    data = json.loads((tmp_path / "pointer.json").read_text())
    assert out == "Pointing at Night Shift." and (data["x"], data["y"]) == (120.0, 40.0)
    assert data["until"] > 0
