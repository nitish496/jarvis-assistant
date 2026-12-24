"""The look: colours by state, the briefing cards, "Jarvis noticed", due badges and the words on the system panel.
How it looks is checked in a browser; here the parts that must not drift are pinned down, and the small pieces of logic
are run with node where it is installed."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parent.parent / "jarvis" / "web"
node = pytest.mark.skipif(not shutil.which("node"), reason="needs node")


def read(name):
    return (WEB / name).read_text(encoding="utf-8")


def run_js(code):
    r = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def function(source, name):
    """One function of a page script, by its indentation."""
    return re.search(rf"^  function {name}\(.*?^  }}", source, re.S | re.M).group(0)


def test_the_state_colours_are_the_same_in_the_core_the_page_and_the_notch():
    tones = {m[1]: m[2] for m in re.finditer(r"(\w+): \[(\d+, \d+, \d+)\]", read("core.js").split("JarvisTones = {")[1].split("}")[0])}
    assert set(tones) == {"listening", "speaking", "thinking", "waiting_permission"}
    for page in ("style.css", "notch.html"):
        css = read(page)
        for state, rgb in tones.items():
            rule = re.search(rf'body\[data-state="{state}"\][^{{]*{{ --state: rgb\(([^)]*)\)', css)
            assert rule and rule[1] == rgb, (page, state)


def test_the_accent_still_colours_the_core_and_the_wave():
    app, core3d = read("app.js"), read("core3d.js")
    assert app.count("window.JarvisAccent.apply(") == 2 and "[core]" not in app
    assert "setAccent(rgb) { acc = rgb; wake(); }" in core3d and "JarvisTones[state] || acc" in core3d


@node
def test_a_dark_accent_is_still_readable():
    got = run_js("""
      const set = {}; global.window = global; global.document = { documentElement: { style: { setProperty: (k, v) => { set[k] = v; } } } };
      %s
      const rgb = (s) => s[0] === "#" ? (s.length === 4 ? [255, 255, 255] : [1, 3, 5].map((i) => parseInt(s.slice(i, i + 2), 16))) : s.match(/\\d+/g).map(Number);
      const out = ["#57cfff", "#1a1a40", "#000000", "#fb7185", "#ffffff"].map((h) => { JarvisAccent.apply(h, []);
        return [set["--acc"], JarvisAccent.contrast(rgb(set["--acc-ink"]), [18, 24, 34]), JarvisAccent.contrast(rgb(set["--on-acc"]), rgb(h))]; });
      console.log(JSON.stringify(out));""" % read("core.js"))
    for hexv, text, on_button in got:
        assert text >= 4.5 and on_button >= 4.4, hexv
    assert got[1][0] == "#1a1a40"                                       # the colour itself stays what he chose


@node
def test_due_badges_say_when_in_words():
    got = run_js(function(read("app.js"), "dueBadge") + """
      const day = (n) => { const d = new Date(); d.setHours(12); d.setDate(d.getDate() + n);
        return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; };
      console.log(JSON.stringify([-3, -1, 0, 1, 3, 20].map((n) => dueBadge(day(n), false)).concat(dueBadge(day(-3), true), dueBadge(null), dueBadge("whenever"))));""")
    text = [b["text"] for b in got]
    assert text[:4] == ["Overdue 3 days", "Overdue 1 day", "Today", "Tomorrow"]
    assert text[4].endswith("day") and re.match(r"\d+ \w+", text[5])
    assert [b["cls"] for b in got[:4]] == ["late", "late", "today", "soon"]
    assert got[6]["cls"] == "" and "Overdue" not in text[6]              # a finished task is not overdue
    assert text[7] == "" and text[8] == "whenever"


def test_the_system_panel_has_a_word_for_each_thing_that_needs_him():
    stats = function(read("app.js"), "setStats")
    for word in ("nearly full", "tight", "low, plug in", "very busy", "all fine"):
        assert word in stats
    assert "hotCpu > 2" in stats                                         # one busy moment is not news


def test_briefing_takes_rows_items_and_line_as_text_and_can_be_closed():
    app = read("app.js")
    code = function(app, "showBriefing")
    assert "innerHTML" not in code and "textContent" in code
    assert "Array.isArray(r.items)" in code and "if (line)" in code      # old rows have neither
    assert 'showBriefing(ev.rows || [], ev.line || "")' in app and '$("brief-x").onclick' in app
    assert ".asking .brief { visibility: hidden; }" in read("style.css")     # a permission question goes first


def test_suggestions_follow_the_contract_and_are_only_text():
    js, page = read("suggest.js"), read("index.html")
    assert "innerHTML" not in js and "insertAdjacentHTML" not in js
    for piece in ('type: "suggestion_answer"', '"yes"', '"later"', '"no"', '"never"', 'type: "proactive"', 'type: "proactive_unmute"', "Don't suggest this kind"):
        assert piece in js, piece
    for ident in re.findall(r'\$\("([\w-]+)"\)', js):
        assert f'id="{ident}"' in page, ident
    assert re.search(r'id="noticed"[^>]* hidden', page)                  # nothing to say: no empty box
    assert page.index('src="suggest.js"') < page.index('src="app.js"')
    app = read("app.js")
    assert 'case "suggestions": JarvisSuggest.render(ev.items)' in app and 'case "proactive": JarvisSuggest.setProactive(ev)' in app
    assert "JarvisSuggest.render(ev.suggestions)" in app                 # and after a reconnect
    assert "panel.inert = waiting" in js and "JarvisSuggest.ask(!!first)" in app


def test_a_double_click_answers_one_suggestion_only():
    assert "openedAt < 450" in read("suggest.js") and "hintAt < 450" in read("notch.js")


def test_the_notch_hint_never_takes_the_keyboard_or_opens_the_notch():
    js = read("notch.js")
    code = js.split("// ---------------------------------------------------------------- the best suggestion")[1].split("// ----")[0]
    assert "native(" not in code and "focus()" not in code and "innerHTML" not in code
    assert 'addEventListener("mousedown", (e) => e.preventDefault())' in code
    assert ".ask.on ~ .hint" in read("notch.html")                       # a question goes first


def test_motion_stops_when_he_asks_for_less():
    assert "@media (prefers-reduced-motion: reduce) { * { animation: none !important; transition: none !important; } }" in read("style.css")
    assert read("core.js").count("prefers-reduced-motion") == 2 and "prefers-reduced-motion" in read("core3d.js")
