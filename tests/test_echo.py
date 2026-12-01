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


def test_own_sentence_with_his_name_is_not_a_cut_in():
    from jarvis.voice.controller import probe_is_echo
    said = {"good", "morning", "my", "name", "is", "jarvis", "i'm", "from", "the", "office", "today"}
    assert probe_is_echo("Good morning, my name is Jarvis. I'm from the!", said)
    assert not probe_is_echo("Jarvis, stop", said)               # a real short cut-in is kept
    assert not probe_is_echo("Jarvis", said)
    assert not probe_is_echo("please open my calendar for tomorrow", said)


def test_his_own_go_ahead_is_not_a_request_but_yours_is():
    from jarvis.voice.controller import is_ack_echo
    assert is_ack_echo("Go ahead, sir.")
    assert is_ack_echo("go ahead sir")
    assert not is_ack_echo("go ahead")                 # your plain "go ahead" is an answer
    assert not is_ack_echo("go ahead and send the draft")
    assert not is_ack_echo("yes")


def test_greeting_matches_the_hour():
    from jarvis.voice.controller import greeting_for
    assert greeting_for(9) == "Good morning, sir." and greeting_for(14) == "Good afternoon, sir."
    assert greeting_for(19) == "Good evening, sir."
    assert greeting_for(1) == "Hello, sir." and greeting_for(2) == "Hello, sir."   # no "good morning" at 2 am


def test_speech_models_are_released_after_a_long_quiet_time():
    from jarvis.voice.stt import IDLE_UNLOAD_SECONDS, STT as Transcriber
    t = Transcriber.__new__(Transcriber)
    import threading, time
    t._models, t._lock, t._last_use = {"x": object()}, threading.Lock(), time.time() - IDLE_UNLOAD_SECONDS - 5
    assert t.unload_idle() is True and t._models == {}
    t._models, t._last_use = {"y": object()}, time.time()
    assert t.unload_idle() is False and t._models


def test_sound_heard_during_or_just_after_his_speech_is_his_own():
    from jarvis.voice.controller import ECHO_TAIL, heard_while_he_spoke
    assert heard_while_he_spoke(True, False, 0.0, 100.0)                       # captured while he talked
    assert heard_while_he_spoke(False, True, 0.0, 100.0)                       # still talking
    assert heard_while_he_spoke(False, False, 100.0, 100.0 + ECHO_TAIL - 0.1)  # the echo tail
    assert not heard_while_he_spoke(False, False, 100.0, 100.0 + ECHO_TAIL + 0.1)   # a real reply after the tail


def test_half_duplex_is_off_by_default_so_the_name_can_interrupt():
    from jarvis.voice import controller as C
    assert C.HALF_DUPLEX is False
