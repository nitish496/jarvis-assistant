"""Telugu and Hindi yes, no and stop must reach the fast path whole (the old cleaner cut their words to pieces)."""
import pytest

from jarvis.brain import _NO, _STOP, _YES, _norm


@pytest.mark.parametrize("text", ["అవును", "సరే!", "ఓకే", "हाँ", "ठीक है", "जी हाँ"])
def test_yes_in_telugu_and_hindi(text):
    assert _norm(text) in _YES


@pytest.mark.parametrize("text", ["వద్దు", "కాదు.", "నహీం".replace("నహీం", "नहीं"), "रहने दो"])
def test_no_in_telugu_and_hindi(text):
    assert _norm(text) in _NO


@pytest.mark.parametrize("text", ["ఆపు", "ఆపండి!", "చాలు", "रुको,", "बंद करो"])
def test_stop_in_telugu_and_hindi(text):
    assert _norm(text) in _STOP


def test_words_are_not_cut_and_english_unchanged():
    assert _norm("అవును") == "అవును"
    assert _norm("  Hello,   World! It's  ") == "hello world it's"


@pytest.mark.parametrize("text", ["good morning", "Hey Jarvis, good morning sir", "శుభోదయం", "గుడ్ మార్నింగ్ సర్",
                                  "హే జార్విస్ గుడ్ మార్నింగ్", "सुप्रभात", "गुड मॉर्निंग"])
def test_morning_greeting_starts_the_briefing(text):
    from jarvis.brain import _MORNING
    assert _MORNING.match(text.strip())


@pytest.mark.parametrize("text", ["good morning what is the weather", "శుభోదయం టైమ్ ఎంత", "good evening"])
def test_longer_or_other_greetings_do_not(text):
    from jarvis.brain import _MORNING
    assert not _MORNING.match(text.strip())


def test_voice_controller_knows_hindi_stop_yes_no_and_goodbye():
    from jarvis.voice import controller as c
    assert c.is_stop("रुको") and c.is_stop("బస్".replace("బస్", "बस")) and c.is_stop("ఆపు")
    assert not c.is_stop("गाना बंद करो ज़ोर से")
    from jarvis.core import answer_of               # voice answers use the shared rule
    assert answer_of("हाँ") is True and answer_of("ठीक है") is True and answer_of("नहीं") is False and answer_of("అవును") is True
    assert c.END_CONVO.match("धन्यवाद") and c.END_CONVO.match("ధన్యవాదాలు") and not c.END_CONVO.match("गाना चलाओ")
