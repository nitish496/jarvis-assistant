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


def test_risky_clicks_ask_first_and_plain_ones_do_not():
    from jarvis.tools import registry
    t = registry.REGISTRY["browser_click"]
    assert t.must_ask({"target": "Send"}) and t.must_ask({"target": "Buy now"}) and t.must_ask({"target": "Delete"})
    assert not t.must_ask({"target": "Learn more"})
    browser.LAST_CONTROLS.clear()
    assert t.must_ask({"index": 4})                      # words never read: ask
    browser.LAST_CONTROLS.update({4: "Next page", 5: "Place order"})
    assert not t.must_ask({"index": 4}) and t.must_ask({"index": 5})


def test_click_by_words_will_not_land_on_an_unnamed_send_button(monkeypatch):
    seen = []

    async def run_js(js):
        seen.append(js)
        return "risky:Send"
    monkeypatch.setattr(browser, "_run_js", run_js)
    try:
        asyncio.run(browser.browser_click("se"))
        raise AssertionError("expected ToolError")
    except ToolError as e:
        assert "Send" in str(e)
    assert "/\\b(send|" in seen[0]


def test_type_picks_the_setter_for_the_box_kind(monkeypatch):
    seen = []

    async def run_js(js):
        seen.append(js)
        return "typed"
    monkeypatch.setattr(browser, "_run_js", run_js)
    assert asyncio.run(browser.browser_type("hi")) == "Typed it into the box. Not sent yet."
    assert "pick instanceof HTMLTextAreaElement?HTMLTextAreaElement.prototype:HTMLInputElement.prototype" in seen[0]


def test_send_is_only_reported_when_the_page_took_it(monkeypatch):
    answers = iter(["typed", "keys", "still"])

    async def run_js(js):
        return next(answers)
    monkeypatch.setattr(browser, "_run_js", run_js)
    try:
        asyncio.run(browser.browser_type("hi", send=True))
        raise AssertionError("expected ToolError")
    except ToolError as e:
        assert "did not take" in str(e)
    answers2 = iter(["typed", "form", "cleared"])

    async def run_js2(js):
        return next(answers2)
    monkeypatch.setattr(browser, "_run_js", run_js2)
    real_sleep = asyncio.sleep
    monkeypatch.setattr(browser.asyncio, "sleep", lambda s: real_sleep(0))
    assert asyncio.run(browser.browser_type("hi", send=True)) == "Typed it and sent it."


def test_maximise_spelling_moves_the_window():
    from jarvis import fastinfo
    name, inp = fastinfo.action_for("move safari to maximise")
    assert name == "arrange_windows" and inp["placements"][0]["where"] == "maximize"
