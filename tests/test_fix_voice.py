"""Fixes from the voice review (JV-01 to JV-20): real classes with a fake mic, ears, sound output and hub loop."""
import asyncio
import os
import sys
import threading
import time
import types

import numpy as np
import pytest

from jarvis import glow_control, instant, settings, timing
from jarvis.core import Hub
from jarvis.voice import audio, charon, kokoro
from jarvis.voice import controller as C
from jarvis.voice.stt import fix_words


class Spk:
    def __init__(self):
        self.is_speaking, self.speaking_until, self.said, self.stops = False, 0.0, [], 0

    def speak(self, text):
        self.said.append(text)

    def stop(self):
        self.stops += 1
        self.is_speaking = False


class Wake:
    def score(self, f):
        return 0.0


class Ears:
    mode, last_lp, fast_lp, FAST_SURE, last_lang = "en", -0.2, -0.2, -0.5, "en"

    def __init__(self, fn):
        self.fn, self.clips = fn, []

    def warm_up(self):
        pass

    def transcribe(self, a):
        self.clips.append(len(a) / 16000)
        return self.fn(a)

    transcribe_fast = transcribe


class Rig:
    def __init__(self, handler=None):
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()
        self.hub, self.sub = Hub(), []
        self.hub.bind_loop(self.loop)

        async def take(text, src):
            self.sub.append((text, src))
        self.hub.set_command_handler(handler or take)

    def flush(self):
        asyncio.run_coroutine_threadsafe(asyncio.sleep(0.02), self.loop).result(5)

    def voice(self, src=(), says="", spk=None):
        v = C.VoiceController(frame_source=iter(src), speaker=spk or Spk(), wake=Wake(), use_hotkey=False, hub=self.hub,
                              stt=Ears(says if callable(says) else lambda a: says), chime=False, log=lambda *_: None)
        v.media_override = False
        return v


@pytest.fixture
def rig():
    r = Rig()
    yield r
    r.flush()
    r.loop.call_soon_threadsafe(r.loop.stop)


def loud(n, amp=3000):
    one = (amp * np.where(np.arange(1280) % 2, 1, -1)).astype(np.int16)
    return [one.copy() for _ in range(n)]


def quiet(n):
    return [np.zeros(1280, np.int16) for _ in range(n)]


def until(cond, limit=3.0):
    end = time.monotonic() + limit
    while not cond() and time.monotonic() < end:
        time.sleep(0.01)
    return cond()


def utt(**kw):
    d = dict(frames=loud(12), scores=[0.0] * 12, ptt=False, busy=False, speaking=False, t_start=1.0, t_end=2.0)
    return C.Utterance(**{**d, **kw})


# ------------------------------------------------------------------ JV-01
def test_state_goes_back_to_idle_when_the_conversation_window_runs_out(rig):
    seen = []

    def src():
        yield from quiet(12)
        yield from loud(12)
        yield from quiet(20)
        assert until(lambda: rig.sub)
        rig.flush()
        yield from quiet(60)
        rig.flush()
        seen.append(rig.hub.state)
        yield from quiet(int(125 / C.FRAME_SECONDS))
        rig.flush()
        seen.append(rig.hub.state)
    v = rig.voice(src(), "Jarvis, what time is it")
    v.start()
    assert v.wait_done(20)
    assert seen == ["listening", "idle"]            # listening while he may go on without the name, then idle


def test_a_sleeping_microphone_is_not_listening(rig, monkeypatch):
    v = rig.voice()
    v.mic, v.frame_source, v.mic_sleeping = types.SimpleNamespace(stop=lambda: None, start=lambda: None), None, True
    v._convo_end, v._clock = 5.0, 6.0
    monkeypatch.setattr("jarvis.power.away", lambda limit: True)
    rounds = iter([False, True])
    monkeypatch.setattr(v._stop, "wait", lambda t: next(rounds))
    rig.hub.state = "listening"
    v._sleep_watch()
    rig.flush()
    assert rig.hub.state == "idle" and v._convo_end == 0


def test_the_hub_knows_when_he_is_speaking_but_a_tv_does_not_count(rig):
    seen = {}

    def src():
        yield from quiet(12)
        yield from loud(20)
        rig.flush()
        seen["tv"] = getattr(rig.hub, "user_speaking", False)
        yield from quiet(20)
        v.ptt_down()
        rig.flush()
        seen["pressed"] = rig.hub.user_speaking
        yield from loud(10)
        v.ptt_up()
        yield from quiet(20)
        until(lambda: rig.sub)
        rig.flush()
        seen["after"] = rig.hub.user_speaking
    v = rig.voice(src(), "open safari")
    v.start()
    assert v.wait_done(20)
    assert seen == {"tv": False, "pressed": True, "after": False}


# ------------------------------------------------------------------ JV-03
def _asking():
    """A rig whose request waits for his OK."""
    box = {}

    async def handler(text, src):
        box.setdefault("answers", []).append(await r.hub.ask_permission("Send the mail?") if text == "send it" else text)
    r = Rig(handler)
    r.hub.submit_threadsafe("send it")
    assert until(lambda: r.hub.has_pending_permission)
    return r, box


def test_push_to_talk_yes_answers_the_waiting_question():
    r, box = _asking()
    v = r.voice()
    v._hotkey_down()
    r.flush()
    assert r.hub.has_pending_permission
    v._act("yes", "ptt")
    assert until(lambda: box.get("answers")) and box["answers"] == [True]


def test_jarvis_yes_over_his_speech_answers_the_waiting_question():
    r, box = _asking()
    s = Spk()
    s.is_speaking = True
    v = r.voice(says="Jarvis, yes", spk=s)
    v._handle(utt(busy=True, speaking=True))
    assert until(lambda: box.get("answers")) and box["answers"] == [True] and s.stops


def test_stop_and_a_new_request_still_refuse_the_question():
    r, box = _asking()
    r.voice()._act("stop", "wake")
    assert until(lambda: box.get("answers")) and box["answers"] == [False]
    r, box = _asking()
    v = r.voice()
    v._hotkey_down()
    v._act("open safari", "ptt")
    assert until(lambda: "open safari" in box.get("answers", [])) and not r.hub.has_pending_permission
    assert True not in box["answers"]


def test_push_to_talk_without_a_question_still_cuts_the_request_off():
    async def slow(text, src):
        await asyncio.sleep(30)
    r = Rig(slow)
    r.hub.submit_threadsafe("a long one")
    assert until(lambda: r.hub.busy)
    r.voice()._hotkey_down()
    assert until(lambda: not r.hub.busy)


# ------------------------------------------------------------------ JV-05, JV-06, JV-10
def test_push_to_talk_over_his_speech_takes_only_what_was_said_after_the_press(rig):
    s = Spk()
    s.is_speaking = True

    def src():
        yield from loud(60)
        v.ptt_down()
        yield from loud(25)
        v.ptt_up()
        yield from quiet(30)
    v = rig.voice(src(), lambda a: "clip", s)
    v._probe = lambda *a: setattr(v, "_probe_busy", False)
    v.start()
    assert v.wait_done(20)
    rig.flush()
    assert len(v.stt.clips) == 1 and 2.0 <= v.stt.clips[0] <= 2.6, v.stt.clips
    assert rig.sub == [("clip", "hotkey")]


def test_a_released_push_to_talk_ends_at_once_in_a_noisy_room(rig):
    def src():
        v.ptt_down()
        yield from loud(25)
        v.ptt_up()
        yield from loud(300, amp=600)
    v = rig.voice(src(), lambda a: "open safari")
    v.start()
    assert v.wait_done(20)
    assert v.stt.clips[0] < 2.0 + 0.6, v.stt.clips


def test_pressing_again_within_the_tail_keeps_the_first_words(rig):
    def src():
        v.ptt_down()
        yield from loud(20)
        v.ptt_up()
        yield from quiet(2)
        v.ptt_down()
        yield from loud(20)
        v.ptt_up()
        yield from quiet(20)
    v = rig.voice(src(), lambda a: "open safari")
    v.start()
    assert v.wait_done(20)
    assert len(v.stt.clips) == 1 and v.stt.clips[0] > 3.2


def test_a_push_to_talk_that_is_never_released_ends_by_itself(rig):
    rig.hub.listening_paused = True                 # MIC OFF: without the key nothing may be taken

    def src():
        v.ptt_down()
        yield from loud(1200)
    v = rig.voice(src(), "people talking in the room")
    v.start()
    assert v.wait_done(20)
    rig.flush()
    assert not v._ptt_down and not v._ptt_active and len(v.stt.clips) == 1 and v.stt.clips[0] <= 30.1
    assert rig.hub.user_speaking is False


# ------------------------------------------------------------------ JV-09
def test_typing_mode_never_types_his_own_voice(rig):
    s = Spk()
    v = rig.voice(says="Jarvis, start typing", spk=s)
    typed = []
    v._type_phrase = typed.append
    v._handle(utt())
    assert v.dictating
    v.stt.fn = lambda a: "Typing mode on, sir. Speak, and I will type it."
    v._handle(utt(busy=True, speaking=True))
    s.speaking_until = time.time()                  # its echo, just after he stopped
    v._handle(utt())
    v.stt.fn = lambda a: "Something he read out in another way."
    v._handle(utt(busy=True, speaking=True))
    assert typed == []
    v.stt.fn = lambda a: "the meeting moved to friday"
    v._handle(utt())
    assert typed == ["the meeting moved to friday"]


# ------------------------------------------------------------------ JV-14, JV-15, JV-20
def test_only_a_command_changes_conversation_mode():
    for q in ("what is conversation mode?", "is conversation mode on?", "how do I turn off conversation mode",
              "conversation mode", "don't turn on conversation mode", "should conversation mode be on"):
        assert C.convo_switch(q) is None, q
    for q in ("turn on conversation mode", "conversation mode on", "can you start hands-free mode?"):
        assert C.convo_switch(q) is True, q
    for q in ("turn off conversation mode", "stop conversation mode", "Conversation mode off."):
        assert C.convo_switch(q) is False, q


def test_a_question_about_conversation_mode_reaches_the_model(rig):
    settings.put("conversation", "on")
    v = rig.voice()
    v._act("what is conversation mode?", "wake")
    assert C.conversation_on() and v.events[-1][0] == "submit"


@pytest.mark.parametrize("word", ["అవును", "हाँ", "వద్దు", "okay", "yes", "ఆపు"])
def test_one_word_answers_count_in_conversation(rig, word):
    v = rig.voice()
    v._convo_hears(word)
    assert v.events[-1][0] in ("submit", "interrupt"), v.events


def test_other_single_words_are_still_ignored_in_conversation(rig):
    v = rig.voice()
    v._convo_hears("banana")
    assert v.events[-1][0] == "ignored-short"


def test_the_stop_button_closes_the_conversation_window(rig):
    v = rig.voice()
    rig.hub.subscribe(v._on_event)
    v._clock, v._convo_end, v._convo_turn, v._prev_state = 50.0, 49.0, True, "thinking"
    rig.hub.interrupt_threadsafe()
    rig.flush()
    assert v._convo_end == 0 and not v._convo_turn


# ------------------------------------------------------------------ JV-02, JV-04, JV-07, JV-08: sound in and out
class Stream:
    """A PortAudio stream: an output's callback runs on its own thread until the stream or PortAudio itself ends."""
    def __init__(self, sd, **kw):
        self.sd, self.kw, self.open = sd, kw, False

    def start(self):
        self.open = True
        self.sd.streams.append(self)
        if self.kw.get("blocksize") == 480:
            threading.Thread(target=self._play, daemon=True).start()

    def _play(self):
        while self.open:
            out = bytearray(960)
            self.kw["callback"](memoryview(out), 480, None, None)
            time.sleep(0.002)

    def abort(self):
        self.open = False

    stop = close = abort


class FakeSD:
    def __init__(self):
        self.streams, self.terminated = [], 0
        self.default = types.SimpleNamespace(device=[0, 0])

    def query_devices(self, i=None):
        d = {"name": "built-in", "max_input_channels": 1}
        return d if i is not None else [d]

    def InputStream(self, **kw):
        return Stream(self, **kw)

    RawOutputStream = InputStream

    def _terminate(self):
        self.terminated += 1
        for s in self.streams:
            s.open = False

    def _initialize(self):
        pass

    def inputs(self):
        return [s for s in self.streams if s.open and s.kw.get("blocksize") == audio.FRAME]


@pytest.fixture
def sd(monkeypatch):
    fake = FakeSD()
    monkeypatch.setitem(sys.modules, "sounddevice", fake)
    monkeypatch.setattr(audio, "_outputs", [])
    monkeypatch.setattr(kokoro.KokoroSpeaker, "_warm", lambda self: None)
    yield fake
    for s in fake.streams:
        s.open = False


def test_opening_the_microphone_leaves_running_speech_alone(sd, rig, monkeypatch):
    monkeypatch.setattr(kokoro, "render", lambda t: b"\1\0" * 24000)
    s = kokoro.KokoroSpeaker(hub=rig.hub)
    s.speak("A sentence that is playing now.")
    assert until(lambda: audio._outputs)
    m = audio.MicStream(log=lambda *_: None)
    m._sys_defaults = lambda: 1
    m._open("audio devices changed")
    assert sd.terminated == 0 and m._refresh_due and len(sd.inputs()) == 1
    assert s.wait_done(3) and until(lambda: not audio._outputs)
    m._open("audio devices changed")                # nothing plays any more: now it looks for new devices
    assert sd.terminated == 1 and not m._refresh_due
    m._close()


def test_a_dead_sound_output_never_blocks_the_voice(sd, rig, monkeypatch):
    monkeypatch.setattr(charon, "OUT_STALL", 0.15)
    monkeypatch.setattr(kokoro, "render", lambda t: b"\1\0" * 24000)
    s = kokoro.KokoroSpeaker(hub=rig.hub)
    s.speak("A sentence that is playing now.")
    assert until(lambda: sd.streams)
    sd.streams[0].open = False                      # the device went away: its callback never runs again
    assert s.wait_done(3) and len(sd.streams) == 2 and s._buffered() == 0      # opened again, and the rest was played
    monkeypatch.setattr(Stream, "_play", lambda self: None)         # no output plays at all
    s.speak("Another sentence for him.")
    assert s.wait_done(3) and not s.is_speaking and s._buffered() == 0


def test_kokoro_goes_on_after_the_sound_output_could_not_be_opened(sd, rig, monkeypatch):
    made, mac = [], []
    monkeypatch.setattr(kokoro, "render", lambda t: (made.append(t), b"\1\0" * 2400)[1])
    s = kokoro.KokoroSpeaker(hub=rig.hub)
    real, s._open_out = s._open_out, lambda: False
    s._say_fallback = lambda gen, text: mac.append((text, s._buffered()))
    s.speak("The first sentence is here.")
    assert s.wait_done(1) and mac == [("The first sentence is here.", 0)]
    s._open_out = real
    s.speak("The second sentence is here.")
    assert s.wait_done(3) and len(made) == 2 and len(mac) == 1


def test_a_microphone_switched_off_during_a_slow_device_check_stays_off(sd, monkeypatch):
    go = threading.Event()
    m = audio.MicStream(log=lambda *_: None)
    m._sys_defaults = lambda: go.wait(3) and 1
    m.start()
    old = m._thread
    monkeypatch.setattr(old, "join", lambda timeout=None: None)         # the check takes longer than stop() waits
    m.stop()
    m.start()                                       # switched on again in that gap: the old watcher must not revive
    new = m._thread
    m2_join = threading.Thread.join
    monkeypatch.setattr(new, "join", lambda timeout=None: None)
    m.stop()
    go.set()
    m2_join(old, 2)
    m2_join(new, 2)
    assert not old.is_alive() and not new.is_alive() and sd.inputs() == [] and m._stream is None


def test_a_microphone_switched_off_while_it_opens_is_closed_again(sd, monkeypatch):
    m = audio.MicStream(log=lambda *_: None)
    m._sys_defaults = lambda: 1
    start = Stream.start
    monkeypatch.setattr(Stream, "start", lambda self: (start(self), m._stop.set()))
    m._open("start")
    assert sd.inputs() == [] and m._stream is None


def test_live_speaker_survives_a_failed_output():
    from jarvis.voice import live_runner as lr
    played = []

    class Out:
        def __init__(self, broken):
            self.broken = broken

        def write(self, b):
            if self.broken:
                raise RuntimeError("Invalid stream pointer")
            played.append(len(b))

        def abort(self):
            pass
        close = abort
    sp = lr.Speaker(Out(True), lambda: Out(False))
    sp.play(b"\0" * sp.PIECE * 3)
    sp.play(b"\0" * sp.PIECE * 2)
    assert until(lambda: len(played) == 2) and until(lambda: not sp.busy())
    sp.close()


# ------------------------------------------------------------------ JV-16, JV-17
def test_a_stopped_telugu_sentence_does_not_hold_up_the_next_reply(monkeypatch):
    monkeypatch.setattr(charon, "indic_quick", lambda: False)
    monkeypatch.setattr(charon, "mac_pcm", lambda *a: pytest.fail("a stopped sentence must not be read"))
    done, t = threading.Event(), time.monotonic()
    charon.speak_indic("తెలుగు", lambda b: None, lambda text, on_chunk: done.wait(2),
                       lambda: time.monotonic() - t > 0.1)
    took = time.monotonic() - t
    done.set()
    assert took < 0.6


def test_charon_reads_the_new_reply_when_it_arrives_while_sentences_are_joined(rig, monkeypatch):
    async def nothing(self):
        return None
    monkeypatch.setattr(charon.CharonSpeaker, "_ensure_session", nothing)
    monkeypatch.setattr(charon.CharonSpeaker, "_reset_session", nothing)
    monkeypatch.setattr(charon.CharonSpeaker, "_open_out", lambda self: True)
    heard = []

    async def synth(self, gen, text, got):
        heard.append(text)
        got.set()
    monkeypatch.setattr(charon.CharonSpeaker, "_synth", synth)
    s = charon.CharonSpeaker(hub=rig.hub)
    real, armed = s._q.get_nowait, [True]

    def get_nowait():
        if armed[0] and threading.current_thread() is s._worker:
            armed[0] = False
            s.stop()                                # he cuts in, and the new reply is queued, right here
            s.speak("The new reply is this one.")
        return real()
    monkeypatch.setattr(s._q, "get_nowait", get_nowait)
    s.speak("The old reply is here now.")
    assert until(lambda: heard) and s.wait_done(2)
    assert heard == ["The new reply is this one."] and not s.is_speaking


# ------------------------------------------------------------------ JV-11, JV-12, JV-13: words
@pytest.mark.parametrize("text", ["close Chrome and Spotify", "close chrome, spotify", "close my eyes", "quit safari or mail",
                                  "What is 9/11?", "what's 24/7", "what is 50% plus 20"])
def test_unclear_instant_phrases_go_to_the_model(text):
    assert instant.route(text) is None


def test_clear_instant_phrases_still_work():
    for t in ("close chrome please", "close Chrome, please."):
        assert instant.route(t).args == {"name": "chrome"}
    assert instant.route("what is 9 / 3").answer == "9 / 3 is 3."
    assert instant.route("calculate 9/3").answer == "9 / 3 is 3."
    assert instant.route("what is 9 divided by 3").answer.endswith("is 3.")


def test_cloud_stays_cloud_in_ordinary_sentences():
    for t in ("What are the best jobs in cloud computing?", "How do I move to cloud infrastructure?",
              "go to cloud computing news", "save it to cloud storage"):
        assert fix_words(t) == t
    assert fix_words("open a new chat in cloud.") == "open a new chat in Claude."
    assert fix_words("switch to cloud and say hello") == "switch to Claude and say hello"


# ------------------------------------------------------------------ JV-18, JV-19
def test_a_reused_glow_pid_is_not_taken_for_the_glow(tmp_path, monkeypatch):
    monkeypatch.setattr(glow_control, "PID", tmp_path / "glow.pid")
    (tmp_path / "glow.pid").write_text(str(os.getpid()))
    cmd = ["/usr/bin/python -m something.else"]
    monkeypatch.setattr(glow_control.subprocess, "run", lambda *a, **k: types.SimpleNamespace(stdout=cmd[0]))
    assert not glow_control._alive()
    cmd[0] = "/usr/bin/python -m jarvis.glow"
    assert glow_control._alive()


def test_pointing_starts_the_glow_process(tmp_path, monkeypatch):
    from jarvis.tools import pointing
    monkeypatch.setattr(pointing, "POINTER", tmp_path / "pointer.json")
    warmed = []
    monkeypatch.setattr(glow_control, "warm", lambda clear=True: warmed.append(clear))
    pointing._write(1, 2, "the button")
    assert warmed == [False] and (tmp_path / "pointer.json").exists()


def test_the_speed_log_leaves_out_idle_hours(rig, tmp_path, monkeypatch):
    monkeypatch.setattr(timing, "FILE", tmp_path / "t.jsonl")
    monkeypatch.setattr(timing, "_t_heard", None)
    v = rig.voice(says="somebody on the television")
    v._handle(utt())
    assert timing._t_heard is None                  # background talk starts no clock
    timing.heard()
    timing._t_heard -= 5400
    timing.spoken()
    assert timing.summary() is None
    v._act("what time is it", "wake")
    timing.spoken()
    assert timing.summary()["turns"] == 1
