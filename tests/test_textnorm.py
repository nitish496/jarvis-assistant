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


def test_wake_word_with_telugu_and_hindi_lead_ins():
    from jarvis.voice.wake import drop_trailing_wake, strip_wake
    assert strip_wake("హే జార్విస్, టైమ్ ఎంత") == (True, "టైమ్ ఎంత")
    assert strip_wake("హలో జార్విస్ మ్యూజిక్ ఆపు")[0] is True
    assert strip_wake("हे जार्विस, समय क्या है") == (True, "समय क्या है")
    assert strip_wake("జార్విస్ గుడ్ నైట్") == (True, "గుడ్ నైట్")
    assert strip_wake("నాకు టైమ్ చెప్పు")[0] is False
    assert drop_trailing_wake("మ్యూజిక్ ఆపు, హే జార్విస్") == "మ్యూజిక్ ఆపు"


def test_reply_language_note_follows_the_letters_not_the_topic():
    n = textnorm.reply_language_note
    assert "English" in n("tell me about my day in Warangal, any weather")
    assert "English" in n("What's the weather like in Hyderabad?")
    assert "Telugu" in n("హైదరాబాద్‌లో వాతావరణం ఎలా ఉంది")
    assert "Telugu" in n("what is the time అని అడుగు")            # any Telugu letters: he is speaking Telugu
    assert "Hindi" in n("आज का मौसम बताओ")
    assert n("nuvvu ela unnav") == "" and n("ok") == "" and n("") == ""      # romanised or unclear: say nothing


def test_the_note_reaches_the_system_prompt(monkeypatch):
    import asyncio
    from jarvis.brain import Brain
    b = Brain(client=object(), speak=lambda t: None)

    async def stop(*a, **k):
        raise asyncio.CancelledError()
    b._loop = stop
    try:
        asyncio.run(b._chat("what is the weather in Hyderabad"))
    except asyncio.CancelledError:
        pass
    assert "answer in English" in b._system()
