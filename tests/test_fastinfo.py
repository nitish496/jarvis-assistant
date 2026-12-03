import asyncio
import datetime as dt

import pytest

from jarvis import config, fastinfo

NOW = dt.datetime(2026, 11, 20, 23, 12)       # a Friday night


@pytest.fixture(autouse=True)
def _sir(monkeypatch):
    monkeypatch.setattr(config, "PERSONA_SIR", True)


@pytest.mark.parametrize("text,expect", [
    ("What time is it?", "It is 11:12 PM, sir."),
    ("what's the time", "It is 11:12 PM, sir."),
    ("Time please", "It is 11:12 PM, sir."),
    ("what day is it today?", "It is Friday, 20 November, sir."),
    ("what's the date", "It is Friday, 20 November, sir."),
    ("ఇప్పుడు టైమ్ ఎంత?", "ఇప్పుడు రాత్రి 11 గంటల 12 నిమిషాలు సర్."),
    ("ఈ రోజు ఏ రోజు", "ఈ రోజు శుక్రవారం, 20 నవంబర్ సర్."),
    ("अभी कितने बजे हैं", "अभी रात के 11 बजकर 12 मिनट हुए हैं सर।"),
    ("आज कौन सा दिन है", "आज शुक्रवार, 20 नवंबर है सर।"),
])
def test_plain_time_and_date_questions_are_answered_at_once(text, expect):
    assert fastinfo.answer(text, NOW) == expect


@pytest.mark.parametrize("text", [
    "what time does the shop open", "remind me at six", "what is the time in Tokyo", "set a timer for ten minutes",
    "what's the weather", "ఈ రోజు వాతావరణం ఎలా ఉంది", "play some music", "date night ideas",
])
def test_anything_else_goes_to_the_model(text):
    assert fastinfo.answer(text, NOW) is None


def test_no_sir_when_the_persona_is_off(monkeypatch):
    monkeypatch.setattr(config, "PERSONA_SIR", False)
    assert fastinfo.answer("what time is it", NOW) == "It is 11:12 PM."


def test_morning_and_noon_wording():
    assert fastinfo.answer("టైమ్ ఎంత", dt.datetime(2026, 1, 1, 9, 5)) == "ఇప్పుడు ఉదయం 9 గంటల 5 నిమిషాలు సర్."
    assert fastinfo.answer("what time is it", dt.datetime(2026, 1, 1, 12, 0)) == "It is 12:00 PM, sir."
    assert fastinfo.answer("what time is it", dt.datetime(2026, 1, 1, 0, 30)) == "It is 12:30 AM, sir."


def test_brain_answers_without_calling_the_model():
    from jarvis.brain import Brain
    said = []
    b = Brain(client=object(), speak=lambda t: said.append(t))

    async def boom(*a, **k):
        raise AssertionError("the model must not be called")
    b._chat = boom
    asyncio.run(b.handle("what time is it?", "voice"))
    assert said and said[0].startswith("It is ") and ("AM" in said[0] or "PM" in said[0])


def test_a_bare_word_is_not_enough():
    assert fastinfo.answer("time", NOW) is None and fastinfo.answer("time?", NOW) is None and fastinfo.answer("date", NOW) is None


@pytest.mark.parametrize("text,expect", [
    ("how much battery do I have?", "Battery is at 84 percent, sir."),
    ("battery", "Battery is at 84 percent, sir."),
    ("బ్యాటరీ ఎంత ఉంది", "బ్యాటరీ 84 శాతం ఉంది సర్."),
    ("बैटरी कितनी है", "बैटरी 84 प्रतिशत है सर।"),
])
def test_battery_questions(text, expect):
    assert fastinfo.answer(text, NOW, bat=(83.6, False)) == expect


def test_battery_charging_and_no_battery():
    assert fastinfo.answer("how's my battery", NOW, bat=(40, True)) == "Battery is at 40 percent, charging, sir."
    assert fastinfo.answer("battery level", NOW, bat=(None, True)) == "This Mac has no battery, sir."
    assert fastinfo.answer("బ్యాటరీ ఎంత", NOW, bat=(None, True)) == "ఈ మ్యాక్‌కి బ్యాటరీ లేదు సర్."


def test_battery_in_other_sentences_goes_to_the_model():
    assert fastinfo.answer("my battery died yesterday", NOW, bat=(50, False)) is None
    assert fastinfo.answer("tell me about battery technology", NOW, bat=(50, False)) is None


@pytest.mark.parametrize("text,tool", [
    ("plan my day", "plan_my_day"), ("What should I do today?", "plan_my_day"),
    ("what's coming up this week", "whats_coming"), ("what is on my plate", "whats_coming"),
    ("list my ideas", "list_ideas"), ("what should I make next?", "pick_idea"),
    ("what did you do for me this week", "week_recap"), ("ఈ వారం ఏమి ఉన్నాయి", "whats_coming"),
])
def test_own_tool_requests_are_recognised(text, tool):
    assert fastinfo.tool_for(text) == tool


@pytest.mark.parametrize("text", ["plan my day around the exam on friday", "what is coming up in the news",
                                  "list my ideas for a horror video and rank them", "what did you do"])
def test_longer_requests_still_go_to_the_model(text):
    assert fastinfo.tool_for(text) is None


def test_brain_speaks_the_tool_result_without_the_model(monkeypatch):
    from jarvis.brain import Brain
    from jarvis.tools import registry
    said = []
    b = Brain(client=object(), speak=lambda t: said.append(t))

    async def fake(name, args):
        return True, "Today's focus: 1. Lab report."
    monkeypatch.setattr(registry, "execute", fake)

    async def boom(*a, **k):
        raise AssertionError("the model must not be called")
    b._chat = boom
    asyncio.run(b.handle("plan my day", "voice"))
    assert said == ["Today's focus: 1. Lab report."]


@pytest.mark.parametrize("text,expect", [
    ("pomodoro", ("start_pomodoro", {})), ("Start a pomodoro", ("start_pomodoro", {})),
    ("focus mode", ("set_focus", {"minutes": 60})), ("focus for 30 minutes", ("set_focus", {"minutes": 30})),
    ("focus for two hours", ("set_focus", {"minutes": 120})), ("focus for an hour", ("set_focus", {"minutes": 60})),
    ("do not disturb for half an hour", ("set_focus", {"minutes": 30})),
    ("turn off focus mode", ("set_focus", {"minutes": 0})), ("stop do not disturb", ("set_focus", {"minutes": 0})),
    ("snooze", ("snooze_reminder", {"minutes": 10})), ("snooze that for 20 minutes", ("snooze_reminder", {"minutes": 20})),
    ("snooze it for an hour", ("snooze_reminder", {"minutes": 60})),
])
def test_small_commands_run_at_once(text, expect):
    assert fastinfo.action_for(text) == expect


@pytest.mark.parametrize("text", ["I need to focus on my exam notes", "snooze my alarm tomorrow morning", "focus the camera",
                                  "tell me about the pomodoro technique", "focus for", "remind me to snooze"])
def test_other_sentences_are_left_to_the_model(text):
    assert fastinfo.action_for(text) is None


def test_brain_runs_a_small_command_without_the_model(monkeypatch):
    from jarvis.brain import Brain
    from jarvis.tools import registry
    said, calls = [], []
    b = Brain(client=object(), speak=lambda t: said.append(t))

    async def fake(name, args):
        calls.append((name, args))
        return True, "Focus on for 30 minutes."
    monkeypatch.setattr(registry, "execute", fake)

    async def boom(*a, **k):
        raise AssertionError("the model must not be called")
    b._chat = boom
    asyncio.run(b.handle("focus for 30 minutes", "voice"))
    assert calls == [("set_focus", {"minutes": 30})] and said and said[0].startswith("Focus on for 30 minutes")


def test_small_hours_are_night_not_afternoon():
    assert fastinfo.answer("టైమ్ ఎంత", dt.datetime(2026, 1, 2, 0, 7)) == "ఇప్పుడు రాత్రి 12 గంటల 7 నిమిషాలు సర్."
    assert fastinfo.answer("టైమ్ ఎంత", dt.datetime(2026, 1, 2, 3, 59)).startswith("ఇప్పుడు రాత్రి 3")
    assert fastinfo.answer("టైమ్ ఎంత", dt.datetime(2026, 1, 2, 4, 0)).startswith("ఇప్పుడు ఉదయం 4")
    assert fastinfo.answer("अभी कितने बजे हैं", dt.datetime(2026, 1, 2, 0, 7)).startswith("अभी रात के 12 बजकर 7")
    assert fastinfo.answer("టైమ్ ఎంత", dt.datetime(2026, 1, 2, 12, 0)).startswith("ఇప్పుడు మధ్యాహ్నం 12")


def test_english_sir_is_not_added_to_telugu_or_hindi_replies(monkeypatch):
    from jarvis.brain import Brain
    monkeypatch.setattr(config, "PERSONA_SIR", True)
    assert Brain._sir("Paused.") == "Paused, sir."
    assert Brain._sir("బ్యాటరీ 98 శాతం ఉంది సర్.") == "బ్యాటరీ 98 శాతం ఉంది సర్."
    assert Brain._sir("बैटरी 98 प्रतिशत है सर।") == "बैटरी 98 प्रतिशत है सर।"
    assert Brain._sir("సరే.") == "సరే."


def test_window_moves_skip_the_model():
    from jarvis import fastinfo as f
    assert f.action_for("put finder on the left") == ("arrange_windows", {"placements": [{"app": "finder", "where": "left"}]})
    assert f.action_for("snap spotify to full screen")[1]["placements"][0]["where"] == "full"
    assert f.action_for("put it on the left") is None
