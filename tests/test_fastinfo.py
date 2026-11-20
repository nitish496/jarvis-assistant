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
