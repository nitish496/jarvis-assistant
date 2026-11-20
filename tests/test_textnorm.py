from jarvis import memory, textnorm
from jarvis.tools import music


def test_clean_keeps_every_script_whole():
    assert textnorm.clean("అవును!") == "అవును"
    assert textnorm.clean("  Hello,  World! It's ") == "hello world it's"
    assert textnorm.clean("a-b %", "%-") == "a-b %"
    assert textnorm.words("హైదరాబాద్‌లో నేను, ఉంటాను.") == ["హైదరాబాద్", "లో", "నేను", "ఉంటాను"]   # a joiner splits like a space: matches the spaced spelling


def test_memory_matches_telugu_notes():
    a, b = "అతను హైదరాబాద్ లో ఉంటాడు", "హైదరాబాద్ లో ఉంటాడు అతను"
    assert memory._tokens(a) and memory._similar(a, b) > 0.9
    assert memory._similar("lives in Delhi", "lives in Delhi city") > 0.5


def test_music_cleaner_keeps_a_telugu_song_name_whole():
    assert music._norm("Play  నాటు నాటు, please!") == "play నాటు నాటు please"
    assert music._norm("Volume up!") == "volume up"
