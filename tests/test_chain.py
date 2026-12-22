"""Server failover, the provider chain, wake word in other scripts, and the risky-click gate."""
import pytest
import asyncio

from jarvis import brain as B
from jarvis import config
from jarvis.core import hub
from jarvis.tools import registry
from jarvis.voice.wake import strip_wake


class Fake(B.Brain):
    def __init__(self, name, fail, **kw):
        super().__init__(**kw)
        self.name, self.fail = name, fail

    async def _loop(self):
        if self.fail:
            raise RuntimeError("503 busy")
        self._parts.append(f"{self.name} here.")
        self.history.append({"role": "assistant", "content": f"{self.name} here."})


def test_busy_server_hands_over_to_the_next(monkeypatch):
    monkeypatch.setenv("JARVIS_LOCAL_FALLBACK", "0")
    monkeypatch.setattr(config, "cloud_chain", lambda: ["a", "b"])
    made = {}
    monkeypatch.setattr(B, "make_brain", lambda name=None, **kw: made.setdefault(name, Fake(name, name == "a", **kw)))

    async def go():
        hub.bind_loop(asyncio.get_running_loop())
        h = B.BrainHost()
        h.mode = "cloud"
        await h.handle("tell me something long and thoughtful", "typed")
        await h.handle("and again please, my good man", "typed")
        return h
    h = asyncio.run(go())
    assert h.active == "b" and made["a"].history == []
    assert [m["role"] for m in made["b"].history] == ["user", "assistant", "user", "assistant"]
    assert h._order()[0] == "b"                      # the failed server is rested, not retried first


def test_last_server_explains_instead_of_failing_over(monkeypatch):
    monkeypatch.setenv("JARVIS_LOCAL_FALLBACK", "0")
    monkeypatch.setattr(config, "cloud_chain", lambda: ["a"])
    monkeypatch.setattr(B, "make_brain", lambda name=None, **kw: Fake(name, True, **kw))
    said = []

    async def go():
        hub.bind_loop(asyncio.get_running_loop())
        h = B.BrainHost(speak=said.append)
        h.mode = "cloud"
        await h.handle("tell me something long and thoughtful", "typed")
    asyncio.run(go())
    assert said == ["Something went wrong on my side."]


def test_chain_uses_only_servers_with_keys(monkeypatch):
    monkeypatch.delenv("JARVIS_CHAIN", raising=False)      # the user's saved server order must not change this test
    for k in ("GROQ_API_KEY", "CEREBRAS_API_KEY", "OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "NVIDIA_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    assert config.cloud_chain() == ["gemini"]
    monkeypatch.setenv("GROQ_API_KEY", "x")
    assert config.cloud_chain()[:2] == ["groq", "gemini"]


def test_wake_word_in_telugu_and_hindi_script():
    assert strip_wake("జార్విస్, పాట పెట్టు") == (True, "పాట పెట్టు")
    assert strip_wake("जार्विस समय क्या है") == (True, "समय क्या है")
    assert strip_wake("పాట పెట్టు")[0] is False


def test_risky_clicks_ask_and_plain_ones_do_not():
    t = registry.REGISTRY["click_on_screen"]
    assert t.must_ask({"target": "the Send button"}) and t.must_ask({"target": "Pay now"})
    assert not t.must_ask({"target": "the student account in the list"})
    assert registry.REGISTRY["send_message"].must_ask({}) and not registry.REGISTRY["ask_site"].must_ask({})


def test_numbered_keys(monkeypatch):
    from jarvis import config
    for n in ("GEMINI_API_KEY", "GEMINI_API_KEY_2", "GEMINI_API_KEY_3"):
        monkeypatch.delenv(n, raising=False)
    assert config.keys("gemini") == []
    monkeypatch.setenv("GEMINI_API_KEY", "a")
    monkeypatch.setenv("GEMINI_API_KEY_3", "c")
    monkeypatch.setenv("GEMINI_API_KEY_2", "a")          # a repeat is counted once
    assert config.keys("gemini") == ["a", "c"]


def test_local_talk_gets_no_tools_and_examples_are_valid():
    import jarvis.tools  # noqa: F401
    from jarvis.local_examples import EXAMPLES
    from jarvis.ollama_brain import OllamaBrain
    from jarvis.tools import registry
    b = OllamaBrain()
    b.history = [{"role": "user", "content": "open safari"}]
    assert any(t["function"]["name"] == "open_app" for t in b._tools())
    b._act = False
    assert b._tools() == []
    msgs = b._messages()
    assert msgs[0]["role"] == "system" and msgs[-1]["content"] == "open safari" and msgs[-2]["role"] == "system"
    for m in EXAMPLES:
        for c in m.get("tool_calls", []):
            f = c["function"]
            assert f["name"] in registry.REGISTRY
            assert set(f["arguments"]) <= set(registry.REGISTRY[f["name"]].input_schema["properties"])


def test_spoken_times():
    from jarvis.tools.personal import _parse
    assert (_parse("today 18:00").hour, _parse("6 pm").hour, _parse("tomorrow 9 am").hour) == (18, 18, 9)
    assert _parse("2026-11-20 07:30").minute == 30


def test_call_gate_hides_and_recovers_written_tool_calls():
    import jarvis.tools  # noqa: F401
    from jarvis.ollama_brain import CallGate

    def run(pieces):
        g = CallGate()
        return "".join(g.feed(p) for p in pieces) + g.flush(), g.call()

    shown, call = run(["Checking for new mail... ", '{"na', 'me": "check_mail", "param', 'eters": {"account": "Google"}}'])
    assert shown == "Checking for new mail... " and call["function"]["name"] == "check_mail"
    assert run(["Use {curly} braces", " like {this}."]) == ("Use {curly} braces like {this}.", None)
    assert run(["ends with {"]) == ("ends with {", None)
    assert run(['{"name": "no_such_tool", "parameters": {}}']) == ("", None)


def test_lessons_use_real_tools_and_local_falls_back_without_adapter(monkeypatch, tmp_path):
    import sys
    sys.path.insert(0, "scripts")
    import jarvis.tools  # noqa: F401
    from jarvis import brain, config
    from jarvis.tools import registry
    from train_data import FLOWS, TALK, TOOLS
    assert len(TALK) > 120 and "open_gmail" in registry.REGISTRY
    for name, asks, args, result, replies in TOOLS:
        assert name in registry.REGISTRY and set(args) <= set(registry.REGISTRY[name].input_schema["properties"])
    for flow in FLOWS:
        assert flow[-1][0] == "a"
    monkeypatch.setattr(config, "TUNED_ADAPTER", tmp_path)          # no adapter here
    assert type(brain.make_brain("local")).__name__ == "OllamaBrain"


def test_add_task_drops_called():
    from jarvis.brain import _ADD_TASK
    assert _ADD_TASK.match("add a task called buy milk").group(1) == "buy milk"
    assert _ADD_TASK.match("add a task buy milk").group(1) == "buy milk"


def test_mix_trained_model_moves_plain_model_speaks(monkeypatch):
    import asyncio

    from jarvis import tuned_brain
    b = tuned_brain.MixBrain()
    call = {"function": {"name": "list_tasks", "arguments": {}}}

    async def pick_call():
        return True, call

    async def pick_talk():
        return False, None

    async def pick_none():
        return None

    # a clear ask: the trained model's call is run as it stands, nothing is spoken yet
    b.history = [{"role": "user", "content": "what tasks do i have"}]
    monkeypatch.setattr(b, "_pick", pick_call)
    asyncio.run(b._route())
    assert asyncio.run(b._raw_stream()) == ("", [call]) and b._first is None
    # "delete it" after earlier talk: only the tool is fixed, the plain model fills in the rest
    b.history = [{"role": "user", "content": "what tasks do i have"}, {"role": "assistant", "content": "One."},
                 {"role": "user", "content": "delete it"}]
    asyncio.run(b._route())
    assert b._first is None and [t["function"]["name"] for t in b._tools()] == ["list_tasks"]
    # plain talk: no tools at all
    monkeypatch.setattr(b, "_pick", pick_talk)
    asyncio.run(b._route())
    assert b._tools() == []
    # trained model cannot be asked: the old one-word router decides
    seen = []

    async def old_route(self):
        seen.append(1)
    monkeypatch.setattr(tuned_brain.OllamaBrain, "_route", old_route)
    monkeypatch.setattr(b, "_pick", pick_none)
    asyncio.run(b._route())
    assert seen == [1]


def test_good_morning_asks_for_the_briefing(monkeypatch):
    import asyncio

    from jarvis import brain as B
    for yes in ["good morning", "Hey Jarvis, good morning.", "Good morning, Jarvis!", "jarvis good morning sir"]:
        assert B._MORNING.match(yes), yes
    for no in ["good morning, what time is it", "say good morning to mom", "good"]:
        assert not B._MORNING.match(no), no

    from jarvis.tools import briefing

    async def fake_day():
        return "## Unread mail\n2 unread"
    monkeypatch.setattr(briefing, "daily_briefing", fake_day)
    b = B.Brain()
    seen = {}

    async def fake_loop():
        seen["ask"], seen["talk_only"] = b.history[-1]["content"], b._talk_only
        b.history.append({"role": "assistant", "content": "Good morning, sir."})
    monkeypatch.setattr(b, "_loop", fake_loop)
    asyncio.run(b.handle("Hey Jarvis, good morning", "voice"))
    assert "2 unread" in seen["ask"] and "News" in seen["ask"] and seen["talk_only"] is True
    assert b._talk_only is False
    assert b.history[0]["content"] == B.MORNING_NOTE          # the gathered pages are not kept


def test_morning_pages_count_the_day():
    import datetime as dt

    from jarvis.brain import morning_pages
    empty = ("## Now\nMonday\n## Open tasks\nNo open tasks.\n## Calendar, today and tomorrow\nNothing in the calendar for then.\n"
             "## Unread mail\nUnread count: 2.\n## Weather\nClear\n## World and India headlines\nA\n## AI news, last two days\nB")
    out = morning_pages(empty, dt.datetime(2026, 11, 16, 8, 0))
    assert "How full the day is: open" in out and "Meetings: none." in out and "Greeting that fits the hour: Good morning." in out
    assert out.index("## Weather") < out.index("## News") < out.index("## Unread mail") < out.index("## Calendar")
    busy = empty.replace("Nothing in the calendar for then.", "10:00 Lab\n15:00 Review\n17:00 Call").replace(
        "No open tasks.", "- report (due today)\n- pay fee (OVERDUE)\n- read (due 2026-12-01)")
    out = morning_pages(busy, dt.datetime(2026, 11, 16, 19, 0))
    assert "How full the day is: full" in out and "Calendar entries, today and tomorrow: 3." in out
    assert "due today or overdue: 2" in out and "Good evening" in out


def test_mail_that_needs_him(monkeypatch, tmp_path):
    import asyncio

    from jarvis import config, mailwatch, reminders
    from jarvis.tools import mail
    monkeypatch.setattr(reminders, "FILE", tmp_path / "reminders.json")      # the autopilot sets a reminder: not in the real file
    monkeypatch.setattr(config, "UNI_DOMAINS", ["student.example.edu", "example.edu"])
    assert mail.judge("Dean", "dean@example.edu", "Circular: exam registration last date")[0] >= 2
    assert mail.judge("Faculty", "x@example.edu", "Hello class")[0] >= 2                  # university mail always
    assert mail.judge("Google", "no-reply@accounts.google.com", "Security alert")[0] >= 2
    assert mail.judge("Crunchyroll", "hi@mail.crunchyroll.com", "Asta is back! Watch now")[0] < 2
    assert mail.judge("Shop", "deals@shop.com", "Last day: 50% off sale")[0] < 2          # a sale is not a deadline
    assert mail.judge("Friend", "a@gmail.com", "lunch?")[0] < 2
    assert mail.judge("Prof", "p@other.edu", "Mail", to_uni=True)[0] >= 2                 # sent to the uni account

    row = lambda i, s: {"n": "1", "id": i, "sender": "Dean", "address": "d@example.edu", "subject": "Fee due",  # noqa: E731
                        "date": "today", "account": "Uni", "uni": True, "score": s, "why": "university"}

    class Hub:
        busy, state = False, "idle"
        quiet = property(lambda self: self.state == "idle")
        def __init__(self): self.said = []
        def activity(self, *a): pass
        def say(self, who, text): pass
        def emit(self, kind, **kw): self.said.append(kw["text"])

    monkeypatch.setattr(mailwatch, "SEEN", tmp_path / "seen.json")
    h = Hub()
    assert asyncio.run(mailwatch.check(h, [row("a", 4)])) == [] and h.said == []          # first pass: quiet
    assert asyncio.run(mailwatch.check(h, [row("a", 4)])) == []                           # nothing new
    assert len(asyncio.run(mailwatch.check(h, [row("a", 4), row("b", 4), row("c", 0)]))) == 1
    assert len(h.said) == 1 and h.said[0].startswith("Sir, new university mail needs you: from Dean, Fee due.")
    assert "reminder" in h.said[0]                                                        # and it set one on its own
    assert asyncio.run(mailwatch.check(h, [row("a", 4), row("b", 4)])) == []              # told once only
    h.state = "speaking"
    assert asyncio.run(mailwatch.check(h, [row("d", 4)])) == []                           # not while he is busy
    h.state = "idle"
    assert len(asyncio.run(mailwatch.check(h, [row("d", 4)]))) == 1


def test_control_space_is_push_to_talk():
    keyboard = pytest.importorskip("pynput.keyboard", reason="the hotkey needs pynput (installed on the Mac)")

    from jarvis import config
    from jarvis.voice.hotkey import key_token
    combos = [{key_token(k) for k in keyboard.HotKey.parse(h)} for h in config.HOTKEYS]
    assert {"ctrl", "space"} in combos and {"alt", "space"} in combos
    assert key_token(keyboard.Key.ctrl_l) == "ctrl" and key_token(keyboard.Key.ctrl_r) == "ctrl"


def test_university_inbox_feed(monkeypatch):
    import datetime as dt

    from jarvis import config
    from jarvis.tools import mail
    monkeypatch.setattr(config, "UNI_DOMAINS", ["example.edu"])
    feed = ("<feed><fullcount>1545</fullcount>"
            "<entry><title>Fee payment last date &amp; hall ticket</title><summary>x</summary><issued>2026-11-16T10:00:00Z</issued>"
            "<id>tag:1</id><author><name>Dean</name><email>dean@example.edu</email></author></entry>"
            "<entry><title>Qubixo is hiring | Apply Now</title><summary>x</summary><issued>2026-11-16T09:00:00Z</issued>"
            "<id>tag:2</id><author><name>Internshala</name><email>a@internshala.com</email></author></entry>"
            "<entry><title>Old circular</title><summary>x</summary><issued>2026-09-01T09:00:00Z</issued>"
            "<id>tag:3</id><author><name>Registrar</name><email>r@example.edu</email></author></entry></feed>")
    total, rows = mail.parse_feed(feed, dt.datetime(2026, 11, 16, 12, 0, tzinfo=dt.timezone.utc))
    assert total == 1545 and [r["n"] for r in rows] == ["U1", "U2", "U3"]
    assert rows[0]["score"] >= 2 and rows[0]["subject"] == "Fee payment last date & hall ticket"
    assert rows[1]["score"] < 2                       # a job site in the university inbox is not pressing
    assert rows[2]["score"] < 2                       # university mail, but months old
    text = mail.attention_text(rows)
    assert "Needing attention: 1. From the university: 1." in text and "not important" in text and "Internshala" not in text


def test_mail_app_inbox_read_in_bulk(monkeypatch):
    import asyncio

    from jarvis import config
    from jarvis.tools import mail, registry
    monkeypatch.setattr(config, "UNI_DOMAINS", ["example.edu"])
    US, RS = "\x1f", "\x1e"
    out = RS.join([US.join(["Google=me@gmail.com", "iCloud=me@icloud.com"]),
                   US.join(["false", "true", "false", "false"]),
                   US.join(["<a>", "<b>", "<c>", "<d>"]),
                   US.join(["Security alert", "read already", "50% off\nsale", "Exam fee due"]),
                   US.join(["Google <no-reply@accounts.google.com>", "X <x@y.com>", "Shop <s@shop.com>", "Dean <d@example.edu>"]),
                   US.join(["Mon", "Mon", "Mon", "Sep"]),
                   US.join(["Google", "Google", "Google", "Google"]),
                   US.join(["1", "1", "1", "60"])]) + "\n"

    async def fake_osa(script, timeout=10.0):
        return 0, out
    monkeypatch.setattr(registry, "osa", fake_osa)
    rows = asyncio.run(mail.mailapp_rows())
    assert [r["n"] for r in rows] == ["1", "3", "4"]                  # the read one is left out; numbers are inbox places
    assert rows[0]["address"] == "no-reply@accounts.google.com" and rows[0]["score"] >= 2
    assert rows[1]["subject"] == "50% off sale" and rows[1]["score"] < 2
    assert rows[2]["uni"] and rows[2]["score"] < 2                    # university, but two months old

    async def empty(script, timeout=10.0):
        return 0, ""
    monkeypatch.setattr(registry, "osa", empty)
    assert asyncio.run(mail.mailapp_rows()) == []


def test_small_files_are_saved_whole(tmp_path, monkeypatch):
    from jarvis import config, memory
    f = tmp_path / "memory.json"
    monkeypatch.setattr(config, "MEMORY_FILE", f)
    memory.add("He likes tea.")
    assert memory.facts() == ["He likes tea."] and not (tmp_path / "memory.json.tmp").exists()


def test_briefing_card_rows_match_the_gathered_day():
    from jarvis.brain import briefing_rows
    data = ("## World news\nA story [Mon]\nAnother story\n## AI news\n(not available: timeout)\n"
            "## Unread mail\nUnread count: 7.\nNewest messages:\n1. x\n"
            "## Mail that needs attention\nNeeding attention: 2. From the university: 1.\n"
            "## Calendar, today and tomorrow\nNothing in the calendar.\n"
            "## Tasks\n- Pay fee (due today)\n- Read book\n")
    rows = {r["label"]: r["value"] for r in briefing_rows(data)}
    assert rows["NEWS"] == "2 headlines worth your time"
    assert rows["MAIL"] == "7 new · 2 need a reply"
    assert rows["CALENDAR"] == "nothing scheduled"
    assert rows["TASKS"] == "2 open"


def test_never_types_into_its_own_dashboard():
    from jarvis.tools.apps import is_self
    assert is_self("python") and is_self("python3.12") and is_self("jarvis")
    assert is_self("safari", "http://127.0.0.1:8765/")
    assert not is_self("claude") and not is_self("safari", "https://claude.ai/new")


def test_its_own_dashboard_is_known_on_another_port(monkeypatch):
    """With JARVIS_PORT (or --port) the dashboard is not on 8765; typing there must still be refused."""
    from jarvis import config
    from jarvis.tools.apps import is_self
    monkeypatch.setattr(config, "PORT", 9100)
    assert is_self("safari", "http://127.0.0.1:9100/") and is_self("google chrome", "http://localhost:9100/#chat")
    assert not is_self("safari", "http://127.0.0.1:8765/")


def test_same_text_typed_again_is_stopped():
    from jarvis.tools import registry
    registry._recent.clear()
    assert registry._repeated("type_text", {"text": "Make a video."}) == ""
    assert "Stopped" in registry._repeated("type_text", {"text": "Make a video."})
    assert registry._repeated("type_text", {"text": "Something else."}) == ""
    for _ in range(5):                               # "next, next, next" is fine
        assert registry._repeated("next_track", {}) == ""
    registry._recent.clear()


def test_claude_is_heard_as_claude():
    from jarvis.voice.stt import fix_words
    assert fix_words("go to the chart called script and animation on cloud code in cloud desktop") == \
        "go to the chat called script and animation on Claude code in Claude desktop"
    assert fix_words("ask cloud to make me a video") == "ask Claude to make me a video"
    for keep in ("save it to cloud storage", "iCloud is full", "the cloud is grey today", "the chart shows sales"):
        assert fix_words(keep) == keep


def test_whisper_noise_is_cleaned():
    from jarvis.voice.stt import clean, has_telugu
    assert clean("Jarvis, open Safari.") == "Jarvis, open Safari."                       # a real command survives
    assert clean("Jarvis, open Safari. Hey Jarvis, what time is it?") == ""             # its own hint read back
    assert clean("I am going to go to the next video. " * 6) == ""                      # a stuck loop on noise
    assert clean("Open the door ఆయాయాయాయాయాయాయాయాయాయాయాయాయ").startswith("Open the door")
    assert clean("") == "" and clean("Thank you.") == ""
    assert has_telugu("ఈ రోజు") and not has_telugu("today")


def test_other_scripts_are_not_read_by_the_english_voice():
    from jarvis.voice.charon import mac_voice_for, other_script
    assert other_script("రేపు ఉదయం ఎనిమిదింటికి లేపుతాను సర్") and other_script("नमस्ते सर")
    assert not other_script("It is ten past four, sir. “Done” — 40%…")
    assert mac_voice_for("మీ phone battery తక్కువ ఉంది") == "Geeta" and mac_voice_for("hello") == ""


def test_telugu_wake_spellings():
    from jarvis.voice.wake import strip_wake
    for w in ("జార్విస్", "చెర్విస్", "చార్విస్"):
        assert strip_wake(f"{w} ఈ రోజు వాతావరణం ఎలా ఉంది") == (True, "ఈ రోజు వాతావరణం ఎలా ఉంది")


def test_live_page_tool_is_registered():
    import jarvis.tools  # noqa: F401
    from jarvis.tools.registry import REGISTRY
    assert REGISTRY["read_live_page"].level == 2 and REGISTRY["read_live_page"].group == "Web"


def test_made_up_youtube_lines_are_dropped():
    from jarvis.voice.stt import clean
    for t in ("I'm going to go to the next video.", "I'm going to go to the next video. I'm going to go to the next one.",
              "Thanks for watching!"):
        assert clean(t) == "", t
    assert clean("go to the next video please") == "go to the next video please"


def test_weather_uses_his_city(monkeypatch):
    from jarvis import config, memory
    from jarvis.tools import web
    monkeypatch.setattr(config, "HOME_CITY", "")
    monkeypatch.setattr(memory, "facts", lambda: ["He is a university student.", "He lives in Pune."])
    assert web.home_city() == "Pune"
    monkeypatch.setattr(config, "HOME_CITY", "Hyderabad")
    assert web.home_city() == "Hyderabad"


def test_notch_page_exists_and_shares_the_core():
    from pathlib import Path
    web = Path(__file__).resolve().parent.parent / "jarvis" / "web"
    page = (web / "notch.html").read_text()
    assert 'src="core.js"' in page and 'src="notch.js"' in page and "row-reverse" in page
    assert 'src="core.js"' in (web / "index.html").read_text()
    assert "window.JarvisCore" in (web / "core.js").read_text()


def test_tabs_are_recorded_and_matched(tmp_path, monkeypatch):
    from jarvis import tabs
    monkeypatch.setattr(tabs, "FILE", tmp_path / "tabs.json")
    tabs.record("https://www.google.com/search?q=miraj")
    tabs.record("https://www.google.com/search?q=miraj")          # not twice
    assert len(tabs._load()) == 1
    keys = tabs._match("https://www.bookmyshow.com/explore/movies/")
    assert {"https://www.bookmyshow.com/explore/movies", "https://www.bookmyshow.com/explore/movies/"} <= set(keys)
    assert all("bookmyshow.com/explore/movies" in k for k in keys)    # (and only the browser's tidied forms of it)
    assert "https://www.google.com/search?q=x" in tabs._match("https://www.google.com/search?q=x")   # query kept
    assert tabs._match("not a url") == []


def test_notch_has_battery_and_stops_drawing_when_closed():
    from pathlib import Path
    web = Path(__file__).resolve().parent.parent / "jarvis" / "web"
    page, js, core = (web / "notch.html").read_text(), (web / "notch.js").read_text(), (web / "core.js").read_text()
    assert 'id="bat"' in page and "setBattery" in js and "battery_percent" in js
    assert "setPaused" in core and "big.setPaused(!open)" in js and "lite: true" in js


def test_reminders_are_spoken_when_due(tmp_path, monkeypatch):
    import datetime as dt
    from jarvis import reminders
    monkeypatch.setattr(reminders, "FILE", tmp_path / "reminders.json")
    reminders.add("Call mom", dt.datetime.now() - dt.timedelta(minutes=1))
    reminders.add("Later", dt.datetime.now() + dt.timedelta(hours=2))
    assert [x["title"] for x in reminders.due()] == ["Call mom"]
    reminders.mark_done([x["id"] for x in reminders.due()])
    assert reminders.due() == [] and "Later" in reminders.pending_text()


def test_dashboard_command_goes_to_the_dashboard(monkeypatch):
    import asyncio
    from jarvis.tools import apps
    calls = []
    async def fake_sh(cmd, timeout=10):
        calls.append(cmd); return 0, ""
    monkeypatch.setattr(apps.registry, "sh", fake_sh)
    assert asyncio.run(apps.open_app("the dashboard")) == "Opened my dashboard."
    assert calls[0][-1].endswith(":8765/")


def test_gmail_tabs_are_recorded_for_closing(tmp_path, monkeypatch):
    import asyncio
    from jarvis import tabs
    from jarvis.tools import mail
    monkeypatch.setattr(tabs, "FILE", tmp_path / "tabs.json")
    async def fake_sh(cmd, timeout=10):
        return 0, ""
    monkeypatch.setattr(mail.registry, "sh", fake_sh)
    asyncio.run(mail.open_gmail("nobody@example.com"))
    assert any("mail.google.com" in x["url"] for x in tabs._load())


def test_bare_continue_is_not_music_unless_music_is_paused(monkeypatch):
    import asyncio
    from jarvis.tools import music
    async def paused(): return False
    monkeypatch.setattr(music, "_music_paused", paused)
    assert asyncio.run(music.try_direct("continue")) is None            # goes on with the last answer
    async def really_paused(): return True
    async def fake_exec(name, inp): return True, "ok"
    monkeypatch.setattr(music, "_music_paused", really_paused)
    monkeypatch.setattr(music.registry, "execute", fake_exec)
    assert asyncio.run(music.try_direct("continue")) is not None


def test_local_model_is_not_a_silent_fallback(monkeypatch):
    from jarvis.brain import BrainHost
    monkeypatch.delenv("JARVIS_LOCAL_FALLBACK", raising=False)
    h = BrainHost.__new__(BrainHost)
    h.mode, h._cool = "cloud", {}
    h._chain = lambda: ["gemini"]
    assert h._order() == ["gemini"]


def test_a_failover_keeps_the_job_the_request_is_about(monkeypatch):
    """"Save that" answered after the first server failed still sees the previous request's actions."""
    monkeypatch.setenv("JARVIS_LOCAL_FALLBACK", "0")
    monkeypatch.setattr(config, "cloud_chain", lambda: ["a", "b"])
    seen = []

    class Saver(Fake):
        async def _loop(self):
            if not self.fail:
                seen.append(registry.recorded_actions())
            await super()._loop()
    monkeypatch.setattr(B, "make_brain", lambda name=None, **kw: Saver(name, name == "a", **kw))

    async def go():
        hub.bind_loop(asyncio.get_running_loop())
        registry.new_turn()                                   # the earlier request opened Notes
        registry._record("open_app", {"name": "Notes"})
        h = B.BrainHost()
        h.mode = "cloud"
        await h.handle("save that as my study set please", "typed")
    asyncio.run(go())
    assert seen == [[("open_app", {"name": "Notes"})]]


def test_effort_goes_only_to_models_that_take_it(monkeypatch):
    b = B.Brain(speak=lambda s: None)
    b._tool_list = lambda: []
    monkeypatch.setattr(config, "EFFORT", "low")
    for model, sent in (("claude-haiku-5-5", True), ("claude-opus-5-5", True), ("claude-haiku-4-5", False),
                        ("claude-sonnet-4-5", False), ("claude-3-5-haiku-latest", False)):
        monkeypatch.setattr(config, "FAST_MODEL", model)
        b._easy = True
        assert ("output_config" in b._request()) is sent, model
    monkeypatch.setattr(config, "FAST_MODEL", "claude-opus-4-5")
    monkeypatch.setattr(config, "EFFORT", "max")
    assert b._request()["output_config"] == {"effort": "high"}       # Opus 4.5 stops at high


def test_easy_check_matches_job_words_only_at_a_word_start():
    assert B.Brain.is_easy("book an airplane seat")                  # "plan" inside "airplane" is not a plan
    assert B.Brain.is_easy("what is a prefix")                       # nor "fix" inside "prefix"
    assert not B.Brain.is_easy("plan my weekend")


def test_easy_check_matches_whole_job_words_with_their_endings():
    for easy in ("how far is the nearest planet", "what is a light fixture", "answer briefly",
                 "what are codes of conduct", "open my codespace", "a banana plantation", "what is a plant"):
        assert B.Brain.is_easy(easy), easy
    for hard in ("set a reminder for six", "rewrite this", "summarize this page", "coding help",
                 "translate hello", "compare two phones", "fixing my wifi", "my morning briefing",
                 "an explanation of this contract", "summarization of my inbox", "comparisons of phones",
                 "translations please", "explain the codebase", "he reminds me", "review my code",
                 "debug the code", "check this code", "coder help", "plan the trip", "fix my laptop", "a written reply to this", "two briefs", "rewrote this email please", "my planner",
                 "planners for kids"):
        assert not B.Brain.is_easy(hard), hard


def test_effort_is_kept_for_model_ids_with_a_region_prefix(monkeypatch):
    b = B.Brain(speak=lambda s: None)
    b._tool_list = lambda: []
    monkeypatch.setattr(config, "EFFORT", "max")
    b._easy = True
    for model, out in (("us.anthropic.claude-opus-5-5", {"effort": "max"}),
                       ("global.anthropic.claude-sonnet-5-5", {"effort": "max"}),
                       ("anthropic.claude-haiku-5-5", {"effort": "max"}),
                       ("us.anthropic.claude-opus-4-5", {"effort": "high"}),
                       ("eu.anthropic.claude-sonnet-4-5", None)):
        monkeypatch.setattr(config, "FAST_MODEL", model)
        assert b._request().get("output_config") == out, model
