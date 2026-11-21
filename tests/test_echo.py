"""Jarvis must not treat its own reply, coming back through the speakers, as a new request."""
import time
from types import SimpleNamespace

from jarvis.voice.controller import VoiceController


class _Speaker:
    def __init__(self, talking, until=0.0):
        self.is_speaking = talking
        self.speaking_until = until


def _fake(said_words, said_age, talking):
    me = SimpleNamespace(_said_words=(time.time() - said_age, said_words),
                         speaker=_Speaker(talking))
    return me


def _check(me, text, speaking=False):
    u = SimpleNamespace(speaking=speaking, busy=False, ptt=False)
    return VoiceController._is_own_echo(me, text, u)


def test_reply_heard_while_talking_is_ignored():
    me = _fake({"it", "is", "nine", "fifteen", "in", "the", "evening", "sir"}, 2, talking=True)
    assert _check(me, "it is nine fifteen in the evening", speaking=True)


def test_same_words_later_are_a_real_request():
    me = _fake({"it", "is", "nine", "fifteen", "sir"}, 30, talking=False)
    assert not _check(me, "what time is it")
    me2 = _fake({"it", "is", "nine", "fifteen", "sir"}, 30, talking=False)
    assert not _check(me2, "it is nine fifteen")


def test_unrelated_speech_while_talking_passes():
    me = _fake({"it", "is", "nine", "fifteen", "sir"}, 1, talking=True)
    assert not _check(me, "open my mail please", speaking=True)


def test_one_word_is_never_an_echo():
    me = _fake({"yes", "sir"}, 1, talking=True)
    assert not _check(me, "yes", speaking=True)
