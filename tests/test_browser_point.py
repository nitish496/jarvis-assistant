"""Browser page tools and pointing: checked with fake page answers (no real browser needed)."""
import asyncio
import json

import pytest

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


class _Page:
    """A fake page for browser_type: answers each script by what it does, and remembers the scripts it ran."""
    def __init__(self, press="form", box="cleared"):
        self.press, self.box, self.ran = press, box, []

    async def __call__(self, js):
        self.ran.append(js)
        if "requestSubmit" in js:
            return self.press
        if "'still':'cleared'" in js:
            return self.box
        if "removeAttribute('data-jtyped')});return 'ok'" in js:
            return "ok"
        return "typed"


def _quick_sleep(monkeypatch):
    real_sleep = asyncio.sleep
    monkeypatch.setattr(browser.asyncio, "sleep", lambda s: real_sleep(0))


def test_send_is_only_reported_when_the_page_took_it(monkeypatch):
    _quick_sleep(monkeypatch)
    monkeypatch.setattr(browser, "_run_js", _Page(press="keys", box="still"))
    with pytest.raises(browser.SendUnclear) as e:
        asyncio.run(browser.browser_type("hi", send=True))
    assert "press return" not in str(e.value).lower()       # pressing return again could send it twice
    monkeypatch.setattr(browser, "_run_js", _Page(press="form", box="cleared"))
    assert asyncio.run(browser.browser_type("hi", send=True)) == "Typed it and sent it."


def test_form_send_with_the_text_still_in_the_box_is_not_called_sent(monkeypatch):
    _quick_sleep(monkeypatch)
    for how in ("form", "button"):
        monkeypatch.setattr(browser, "_run_js", _Page(press=how, box="still"))
        with pytest.raises(browser.SendUnclear):
            asyncio.run(browser.browser_type("hi", send=True))


def test_typed_box_mark_is_cleared_so_a_later_send_uses_the_right_box(monkeypatch):
    page = _Page()
    monkeypatch.setattr(browser, "_run_js", page)
    assert "Not sent" in asyncio.run(browser.browser_type("draft", send=False))
    assert "removeAttribute('data-jtyped')" in page.ran[0]      # old marks go before a box is picked
    assert page.ran[-1].endswith("return 'ok';})()")            # and this mark goes after typing


def test_send_button_is_only_looked_for_next_to_the_box(monkeypatch):
    _quick_sleep(monkeypatch)
    page = _Page()
    monkeypatch.setattr(browser, "_run_js", page)
    asyncio.run(browser.browser_type("hi", send=True))
    press = next(js for js in page.ran if "requestSubmit" in js)
    assert "document.querySelector('main')" not in press and "document.body" not in press
    assert "d<4" in press


def test_click_by_number_refuses_when_the_page_changed(monkeypatch):
    browser.LAST_CONTROLS.clear()
    browser.LAST_CONTROLS.update({3: "Read more"})
    seen = []

    async def run_js(js):
        seen.append(js)
        return "changed"
    monkeypatch.setattr(browser, "_run_js", run_js)
    with pytest.raises(ToolError) as e:
        asyncio.run(browser.browser_click(index=3))
    assert "changed" in str(e.value) and '"Read more"' in seen[0]
    assert browser.LAST_CONTROLS == {}                          # numbers must be read again


def test_click_by_words_checks_title_and_alt_for_risk(monkeypatch):
    seen = []

    async def run_js(js):
        seen.append(js)
        return "risky:Delete"
    monkeypatch.setattr(browser, "_run_js", run_js)
    with pytest.raises(ToolError):
        asyncio.run(browser.browser_click("trash icon"))
    assert "best.title" in seen[0] and "'alt'" in seen[0] and "'placeholder'" in seen[0]


def test_ask_site_does_not_type_twice_when_the_send_is_unclear(monkeypatch):
    from jarvis.tools import web, registry
    import jarvis.tabs as tabs
    key = next(iter(web.TYPE_SITES))
    monkeypatch.setattr(tabs, "open_page", lambda url: asyncio.sleep(0))

    async def page(js):
        return json.dumps([{"i": 1, "kind": "box"}]) if js == browser.INDEX_JS else ""
    monkeypatch.setattr(browser, "_run_js", page)

    async def unclear(text, send=False):
        raise browser.SendUnclear("Typed it, but I cannot tell whether it was sent.")
    monkeypatch.setattr(browser, "browser_type", unclear)
    typed = []

    async def execute(name, inp=None):
        typed.append(name)
        return True, "ok"
    monkeypatch.setattr(registry, "execute", execute)
    out = asyncio.run(web.ask_site(key, "hello"))
    assert "cannot tell" in out and typed == []


def test_maximise_spelling_moves_the_window():
    from jarvis import fastinfo
    name, inp = fastinfo.action_for("move safari to maximise")
    assert name == "arrange_windows" and inp["placements"][0]["where"] == "maximize"


def test_a_box_redrawn_before_the_press_is_not_reported_sent(monkeypatch):
    _quick_sleep(monkeypatch)
    monkeypatch.setattr(browser, "_run_js", _Page(press="none", box="gone"))
    with pytest.raises(browser.SendUnclear) as e:
        asyncio.run(browser.browser_type("hi", send=True))
    assert "not sent" in str(e.value)


def test_a_page_that_stops_answering_after_the_press_is_unclear_not_an_error(monkeypatch):
    """ask_site falls back to typing on the keyboard after a plain ToolError: after a press that would send twice."""
    _quick_sleep(monkeypatch)
    page = _Page(press="form")

    async def run_js(js):
        if "'still':'cleared'" in js:
            raise ToolError("The page did not answer: navigating")
        return await page(js)
    monkeypatch.setattr(browser, "_run_js", run_js)
    with pytest.raises(browser.SendUnclear):
        asyncio.run(browser.browser_type("hi", send=True))
    # and ask_site, seeing that, does not type it a second time
    from jarvis.tools import registry, web
    import jarvis.tabs as tabs
    monkeypatch.setattr(tabs, "open_page", lambda url: asyncio.sleep(0))

    async def site(js):
        return json.dumps([{"i": 1, "kind": "box"}]) if js == browser.INDEX_JS else await run_js(js)
    monkeypatch.setattr(browser, "_run_js", site)
    typed = []

    async def execute(name, inp=None):
        typed.append(name)
        return True, "ok"
    monkeypatch.setattr(registry, "execute", execute)
    asyncio.run(web.ask_site(next(iter(web.TYPE_SITES)), "hello"))
    assert typed == []


def test_a_click_on_a_control_with_no_name_asks_first():
    from jarvis.tools import registry
    browser.LAST_CONTROLS.clear()
    browser.LAST_CONTROLS.update({7: ""})
    assert registry.REGISTRY["browser_click"].must_ask({"index": 7})


def test_the_question_before_a_page_send_says_it_sends_and_what():
    from jarvis.tools import registry
    t = registry.REGISTRY["browser_type"]
    asked = t.describe({"text": "See you at 6", "box": "message", "send": True})
    assert asked.startswith("Send 'See you at 6'") and "message" in asked
    assert not t.describe({"text": "x"}).startswith("Send")
