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
