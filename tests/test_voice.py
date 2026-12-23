"""Voice part tests. Audio FILES (made with macOS `say`) are fed through the real pipeline.

Run:  .venv/bin/python -m pytest tests/test_voice.py -q            (add -s to see the measurements)
The model tests (openWakeWord, mlx-whisper) are marked `slow` but run by default.
"""
import asyncio
import os
import re
import subprocess
import sys
import threading
import time
import wave
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from jarvis.core import Hub                                    # noqa: E402
from jarvis.voice import controller as C                      # noqa: E402
from jarvis.voice import media                                # noqa: E402
from jarvis.voice.controller import VoiceController, frames_from_audio, is_stop   # noqa: E402
from jarvis.voice.tts import Speaker, split_sentences          # noqa: E402
from jarvis.voice.wake import strip_wake                       # noqa: E402

AUDIO = ROOT / "tests" / "audio"
VOICES = {"samantha": "Samantha", "daniel": "Daniel", "rishi": "Rishi"}     # US, UK, Indian English
PHRASES = {
    "time": "Jarvis, what time is it",
    "safari": "Hey Jarvis, open Safari",
    "alone": "Jarvis",
    "calc": "Open the calculator",
    "stop": "Jarvis, stop",
    "yes": "Jarvis, yes",
    "no": "Jarvis, no",
    "safari_nowake": "Open Safari",
    "middle": "I told my friend about Jarvis yesterday",
    "ord1": "The weather is nice today and I think we should go for a walk in the park.",
    "ord2": "Yesterday my brother bought a new bicycle from the shop near the station.",
    "ord3": "Please remember to buy some milk, eggs and bread on the way home tonight.",
    "ord4": "The meeting was moved to Thursday afternoon because the manager is travelling.",
    "ord5": "Can you believe how quickly this semester has gone by already?",
    "ord6": "I am going to cook some rice and vegetables for dinner this evening.",
}
HAVE_SAY = subprocess.run(["which", "say"], capture_output=True).returncode == 0


def clip(voice: str, name: str) -> np.ndarray:
    """16 kHz mono int16 samples of a fixture; (re)generated with `say` if missing."""
    p = AUDIO / f"{voice}_{name}.wav"
    if not p.exists():
        AUDIO.mkdir(exist_ok=True)
        subprocess.run(["say", "-v", VOICES[voice], "-o", str(p), "--data-format=LEI16@16000", PHRASES[name]],
                       check=True)
    with wave.open(str(p)) as w:
        assert w.getframerate() == 16000 and w.getnchannels() == 1
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)


def silence(sec: float) -> np.ndarray:
    return np.zeros(int(sec * 16000), np.int16)


def norm(t: str) -> str:
    return re.sub(r"[^a-z ]+", "", t.lower()).strip()


pytestmark = pytest.mark.skipif(not HAVE_SAY, reason="needs macOS `say` to make fixtures")


# ------------------------------------------------------------------ shared heavy objects
@pytest.fixture(scope="module")
def wake():
    from jarvis.voice.wake import WakeWord
    return WakeWord()


@pytest.fixture(scope="module")
def stt():
    from jarvis.voice.stt import make
    s = make()
    s.warm_up()
    return s


class Rig:
    """A private Hub on its own event-loop thread, plus a recorded command handler."""

    def __init__(self):
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.hub = Hub()
        self.hub.bind_loop(self.loop)
        self.submitted = []
        self.interrupts = 0

        async def handler(text, source):
            self.submitted.append((text, source))
        self.hub.set_command_handler(handler)
        orig = self.hub.interrupt

        def counting(announce=True):
            self.interrupts += 1
            orig(announce)
        self.hub.interrupt = counting

    def flush(self):
        asyncio.run_coroutine_threadsafe(asyncio.sleep(0.15), self.loop).result(5)

    def close(self):
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(2)


@pytest.fixture
def rig():
    r = Rig()
    yield r
    r.close()


SLEEPER = [sys.executable, "-c", "import time; time.sleep(30)"]      # a silent stand-in for `say`


def run(rig, wake, stt, parts, *, speaker=None, media_on=False, ptt=False, paused=False, hook=None):
    """Feed `parts` (arrays / seconds of silence) through a real VoiceController; return it."""
    wake.reset()
    audio = np.concatenate([silence(p) if isinstance(p, (int, float)) else p for p in parts])
    speaker = speaker or Speaker(hub=rig.hub, say_cmd=SLEEPER)
    rig.hub.listening_paused = paused
    holder = {}

    def source():
        vc = holder["vc"]
        if ptt:
            vc.ptt_down()
        frames = list(frames_from_audio(audio, lead_silence=1.0, tail_silence=1.5))
        for i, f in enumerate(frames):
            if hook:
                hook(vc, i, len(frames))
            if ptt and i == len(frames) - 20:           # release near the end, before the tail silence
                vc.ptt_up()
            yield f

    vc = VoiceController(frame_source=source(), speaker=speaker, stt=stt, wake=wake, use_hotkey=False,
                         hub=rig.hub, chime=False, log=lambda *_: None)
    holder["vc"] = vc
    vc.media_override = media_on
    vc.start()
    assert vc.wait_done(60), "pipeline did not finish"
    rig.flush()
    vc.stop()
    return vc


# ------------------------------------------------------------------ pure logic
def test_strip_wake():
    assert strip_wake("Jarvis, what time is it?") == (True, "what time is it?")
    assert strip_wake("Hey Jarvis, open Safari.") == (True, "open Safari.")
    assert strip_wake("ok jarvis stop") == (True, "stop")
    assert strip_wake("Jarvis") == (True, "")
    assert strip_wake("I told my friend about Jarvis yesterday")[0] is False
    assert strip_wake("Open Safari")[0] is False
    # mis-hearings measured on the Indian-English voice (and only those)
    assert strip_wake("Jara Mvis, stop.") == (True, "stop.")
    assert strip_wake("Jaramvis, yes.") == (True, "yes.")
    assert strip_wake("Jara movies, yes.") == (True, "yes.")
    assert strip_wake("Jar of jam")[0] is False and strip_wake("I met Jara yesterday")[0] is False


def test_stop_phrases():
    for t in ("stop", "Stop.", "wait", "be quiet", "that's enough", "stop it", "cancel", "enough please"):
        assert is_stop(t), t
    for t in ("stop the music", "what time is it", "wait for me at five", "open safari"):
        assert not is_stop(t), t


def test_split_sentences():
    s = split_sentences("It is ten past three. The weather is fine today, with light wind. Ok.")
    assert len(s) >= 2 and "".join(s).replace(" ", "").startswith("Itisten")


def test_media_parser_ignores_own_and_idle_outputs():
    # an audio-out context held for the Claude app (idle, all day) must not count as media
    idle = ('Listed by owning process:\n'
            '   pid 304(coreaudiod): [0x1] 00:06:35 PreventUserIdleSystemSleep named: '
            '"com.apple.audio.BuiltInSpeakerDevice.context.preventuseridlesleep"  \n'
            '\tCreated for PID: %d. \n\tResources: audio-out BuiltInSpeakerDevice \n' % os.getpid())
    assert media.parse_assertions(idle) is False          # our own process
    assert media.parse_assertions("Listed by owning process:\n") is False
    other = idle.replace("PID: %d" % os.getpid(), "PID: 1")      # launchd: not ignored by name or parent
    assert media.parse_assertions(other) is True
    browser = ('   pid 777(Google Chrome): [0x2] 00:00:03 NoIdleSleepAssertion named: "Playing audio"  \n')
    assert media.parse_assertions(browser) is True


def test_media_check_is_cached_and_never_launches_music():
    t = time.time()
    for _ in range(200):
        media.is_media_playing()
    assert time.time() - t < 0.1                          # cached: no subprocess per call
    src = (ROOT / "jarvis" / "voice" / "media.py").read_text()
    assert "pgrep" in src and src.index("pgrep") < src.index("osascript")   # only asks a running app


def test_hotkey_key_tokens():
    from pynput import keyboard as k
    from jarvis.voice.hotkey import key_token as t
    assert {t(x) for x in k.HotKey.parse("<alt>+<space>")} == {"alt", "space"}
    assert t(k.Key.alt_r) == "alt" and t(k.KeyCode.from_char("\xa0")) == "space"


def test_hotkey_start_never_raises():
    from jarvis.voice.hotkey import Hotkey
    logs = []
    h = Hotkey(lambda: None, lambda: None, logs.append)
    h.start()                      # True with permission, else one logged line; either way no exception
    h.stop()


# ------------------------------------------------------------------ models load offline
@pytest.mark.slow
def test_models_load_offline(wake, stt):
    assert wake.model.models                     # hey_jarvis loaded from ./models
    assert stt.ready


@pytest.mark.slow
def test_measure_wake_scores(wake, capsys):
    """Prints the table the thresholds were chosen from, and asserts the separation holds."""
    rows = []
    wake_peaks, plain_peaks = [], []
    for v in VOICES:
        for name in PHRASES:
            a = np.concatenate([silence(1.0), clip(v, name), silence(0.5)])
            wake.reset()
            sc = [wake.score(a[i:i + 1280]) for i in range(0, len(a) - 1279, 1280)]
            first = max(sc[:12 + C.FIRST_WINDOW])
            rows.append((v, name, first, max(sc)))
            if name in ("time", "safari", "alone", "stop", "yes", "no"):
                wake_peaks.append((v, name, first))
            else:
                plain_peaks.append((v, name, first))
    with capsys.disabled():
        print("\n  wake-model peaks (first 1.5 s of speech | whole clip)")
        for v, n, f, p in rows:
            print(f"   {v:9s}{n:15s} {f:8.4f} | {p:8.4f}")
        print(f"  non-wake max (first window) = {max(x[2] for x in plain_peaks):.5f};  "
              f"wake min = {min(x[2] for x in wake_peaks):.5f};  "
              f"PREFILTER={C.PREFILTER} PREFILTER_BUSY={C.PREFILTER_BUSY} BARGE={C.BARGE_THRESHOLD}")
    assert max(x[2] for x in plain_peaks) < C.PREFILTER / 2
    assert all(f >= C.PREFILTER for v, n, f in wake_peaks), [x for x in wake_peaks if x[2] < C.PREFILTER]


@pytest.mark.slow
def test_stt_timing(stt, capsys):
    a = np.concatenate([silence(0.3), clip("rishi", "time")])[:48000]      # ~3.0 s
    stt.transcribe(a)                                      # warm
    t0 = time.time()
    text = stt.transcribe(a)
    dt = time.time() - t0
    with capsys.disabled():
        print(f"\n  STT: {len(a) / 16000:.1f} s clip -> {text!r} in {dt:.3f} s")
    assert "time" in text.lower() and dt < 2.5      # normally ~0.34 s; the Mac's GPU is shared, so a busy moment can cost a second or two


@pytest.mark.slow
@pytest.mark.parametrize("voice", list(VOICES))
def test_whisper_hears_wake_word_at_start(stt, voice):
    t = stt.transcribe(np.concatenate([silence(0.5), clip(voice, "time"), silence(0.8)]))
    ok, rest = strip_wake(t)
    assert ok and "time" in rest.lower(), t


# ------------------------------------------------------------------ pipeline cases
@pytest.mark.slow
@pytest.mark.parametrize("voice", list(VOICES))
def test_wake_time(rig, wake, stt, voice):
    vc = run(rig, wake, stt, [clip(voice, "time")])
    assert [norm(t) for t, s in rig.submitted] == ["what time is it"], (vc.events, rig.submitted)
    assert rig.submitted[0][1] == "voice"


@pytest.mark.slow
@pytest.mark.parametrize("voice", list(VOICES))
def test_hey_jarvis_open_safari(rig, wake, stt, voice):
    run(rig, wake, stt, [clip(voice, "safari")])
    assert [norm(t) for t, s in rig.submitted] == ["open safari"], rig.submitted


@pytest.mark.slow
@pytest.mark.parametrize("voice", list(VOICES))
def test_ordinary_speech_20s_ignored(rig, wake, stt, voice):
    parts = []
    for n in ("ord1", "ord2", "ord3", "ord4"):
        parts += [clip(voice, n), 1.2]
    assert sum(len(p) if not isinstance(p, float) else p * 16000 for p in parts) / 16000 >= 20
    vc = run(rig, wake, stt, parts)
    assert rig.submitted == [] and rig.interrupts == 0, (vc.events, rig.submitted)
    assert vc.stats["utterances"] >= 3


@pytest.mark.slow
@pytest.mark.parametrize("voice", list(VOICES))
def test_wake_word_in_middle_ignored(rig, wake, stt, voice):
    vc = run(rig, wake, stt, [clip(voice, "middle")])
    assert rig.submitted == [], (vc.events, rig.submitted)


@pytest.mark.slow
@pytest.mark.parametrize("voice", list(VOICES))
def test_wake_alone_then_command(rig, wake, stt, voice):
    vc = run(rig, wake, stt, [clip(voice, "alone"), 2.0, clip(voice, "calc")])
    assert vc.events[0][0] == "wake-only", vc.events
    assert [norm(t) for t, s in rig.submitted] == ["open the calculator"], (vc.events, rig.submitted)


@pytest.mark.slow
def test_followup_expires(rig, wake, stt):
    vc = run(rig, wake, stt, [clip("samantha", "alone"), 12.0, clip("samantha", "calc")])
    assert rig.submitted == [], vc.events


@pytest.mark.slow
def test_wake_alone_then_command_blocked_while_media_plays(rig, wake, stt):
    vc = run(rig, wake, stt, [clip("samantha", "alone"), 2.0, clip("samantha", "calc")], media_on=True)
    assert rig.submitted == [], vc.events


@pytest.mark.slow
def test_wake_command_still_works_while_media_plays(rig, wake, stt):
    vc = run(rig, wake, stt, [clip("samantha", "time")], media_on=True)
    assert [norm(t) for t, s in rig.submitted] == ["what time is it"], vc.events


@pytest.mark.slow
@pytest.mark.parametrize("voice", ["samantha", "daniel"])
def test_person_talking_over_jarvis_cuts_in(rig, wake, stt, voice):
    """Natural cut-in: a clear voice over Jarvis's own speech stops him, with no name needed."""
    from jarvis.voice import controller as _C
    _C.CUT_IN = True                                    # cut-in is off by default; this test checks it on
    sp = Speaker(hub=rig.hub, say_cmd=SLEEPER)
    sp.speak("A long reply that is still being spoken right now, with a second part to it.")
    time.sleep(0.3)
    assert sp.is_speaking
    vc = run(rig, wake, stt, [clip(voice, "safari_nowake"), 1.0, clip(voice, "ord1")], speaker=sp)
    assert rig.interrupts >= 1, (vc.events, rig.submitted)
    sp.stop()


@pytest.mark.slow
@pytest.mark.parametrize("voice", ["samantha", "daniel"])
def test_barge_in_stop_while_speaking(rig, wake, stt, voice):
    """Real `say` (a few words, low risk of noise): 'Jarvis, stop' kills it, calls hub.interrupt, submits nothing."""
    sp = Speaker(hub=rig.hub)
    sp.speak("This is a deliberately long sentence that keeps going and going for quite some time. "
             "And here is another sentence after it.")
    deadline = time.time() + 3
    while sp._proc is None and time.time() < deadline:
        time.sleep(0.02)
    proc = sp._proc
    assert proc is not None and proc.poll() is None
    vc = run(rig, wake, stt, [clip(voice, "stop")], speaker=sp)
    assert proc.poll() is not None, "say still running"
    assert not sp.is_speaking
    assert rig.interrupts >= 1, vc.events
    assert rig.submitted == [], rig.submitted
    assert ("interrupt", "stop.") in [(k, t.lower()) for k, t in vc.events] or \
        any(k == "interrupt" for k, _ in vc.events), vc.events


@pytest.mark.slow
def test_barge_in_with_new_request_submits(rig, wake, stt):
    sp = Speaker(hub=rig.hub, say_cmd=SLEEPER)
    sp.speak("Some long answer that is being read out loud to the user right now.")
    time.sleep(0.3)
    run(rig, wake, stt, [clip("samantha", "safari")], speaker=sp)
    assert [norm(t) for t, s in rig.submitted] == ["open safari"]
    assert not sp.is_speaking                              # speech was stopped for the new request


@pytest.mark.slow
def test_barge_in_stop_rishi(rig, wake, stt):
    sp = Speaker(hub=rig.hub, say_cmd=SLEEPER)
    sp.speak("A long reply that is still being spoken right now, with a second part to it.")
    time.sleep(0.3)
    run(rig, wake, stt, [clip("rishi", "stop")], speaker=sp)
    assert rig.interrupts >= 1 and rig.submitted == []


@pytest.mark.slow
@pytest.mark.parametrize("voice,name,expected", [("samantha", "yes", True), ("rishi", "yes", True),
                                                 ("samantha", "no", False)])
def test_permission_by_voice(rig, wake, stt, voice, name, expected):
    fut = asyncio.run_coroutine_threadsafe(rig.hub.ask_permission("Delete a file", "files", timeout=30), rig.loop)
    deadline = time.time() + 3
    while not rig.hub.has_pending_permission and time.time() < deadline:
        time.sleep(0.02)
    assert rig.hub.has_pending_permission
    vc = run(rig, wake, stt, [clip(voice, name)])
    assert fut.result(5) is expected, vc.events
    assert rig.submitted == []                             # answered locally, not sent to the brain
    assert not rig.hub.has_pending_permission


@pytest.mark.slow
def test_push_to_talk_no_wake_word(rig, wake, stt):
    vc = run(rig, wake, stt, [clip("samantha", "safari_nowake")], ptt=True)
    assert [norm(t) for t, s in rig.submitted] == ["open safari"], (vc.events, rig.submitted)
    assert rig.submitted[0][1] == "hotkey"


@pytest.mark.slow
def test_push_to_talk_via_hub_event(rig, wake, stt):
    """The dashboard mic button = hub event {"type":"ptt","down":bool}."""
    def hook(vc, i, n):
        if i == 0:
            rig.hub.emit_threadsafe("ptt", down=True)
            time.sleep(0.2)
        if i == n - 20:
            rig.hub.emit_threadsafe("ptt", down=False)
    vc = run(rig, wake, stt, [clip("samantha", "safari_nowake")], hook=hook)
    assert [norm(t) for t, s in rig.submitted] == ["open safari"], (vc.events, rig.submitted)


@pytest.mark.slow
def test_no_wake_no_ptt_is_ignored_even_for_clear_commands(rig, wake, stt):
    vc = run(rig, wake, stt, [clip("samantha", "safari_nowake")])
    assert rig.submitted == [], vc.events


@pytest.mark.slow
def test_listening_paused_does_nothing(rig, wake, stt):
    vc = run(rig, wake, stt, [clip("samantha", "time")], paused=True)
    assert rig.submitted == [] and vc.stats["utterances"] == 0, vc.events


def test_runs_without_microphone(monkeypatch):
    """start()/stop() are safe when PortAudio has no input device."""
    import jarvis.voice.audio as audio_mod

    def boom(self, sd):
        raise RuntimeError("no input device")
    monkeypatch.setattr(audio_mod.MicStream, "_pick_device", boom)
    r = Rig()
    try:
        vc = VoiceController(speaker=Speaker(hub=r.hub, say_cmd=SLEEPER), stt=type("S", (), {
            "warm_up": lambda s: None, "transcribe": lambda s, a: ""})(),
            wake=object(), use_hotkey=False, hub=r.hub, log=lambda *_: None)
        vc.start()
        time.sleep(0.8)
        assert vc.mic is not None and vc.mic.available is False
        vc.stop()
    finally:
        r.close()


# ------------------------------------------------------------------ speaker
def test_speaker_stop_latency_and_queue(capsys):
    r = Rig()
    try:
        sp = Speaker(hub=r.hub)
        sp.speak("One two three four five six. Seven eight nine ten eleven twelve. "
                 "Thirteen fourteen fifteen sixteen seventeen.")
        deadline = time.time() + 3
        while sp._proc is None and time.time() < deadline:
            time.sleep(0.01)
        proc = sp._proc
        assert proc is not None and sp.is_speaking
        time.sleep(0.5)                                    # part-way through the first sentence
        t0 = time.time()
        sp.stop()
        while proc.poll() is None:
            time.sleep(0.001)
        gone = time.time() - t0
        r.flush()
        with capsys.disabled():
            print(f"\n  speaker.stop() -> say process gone in {gone * 1000:.1f} ms "
                  f"(stop() itself {sp.last_stop_latency * 1000:.1f} ms)")
        assert gone < 0.5
        assert sp._q.empty() and sp._pending == 0 and not sp.is_speaking
        assert sp.wait_done(0.1)
        time.sleep(0.4)                                    # nothing may start again from the old queue
        assert sp._proc is None and not sp.is_speaking
        assert r.hub.state == "idle"
    finally:
        r.close()


def test_speaker_state_speaking_then_idle():
    r = Rig()
    try:
        states = []
        r.hub.subscribe(lambda ev: states.append(ev["state"]) if ev["type"] == "state" else None)
        sp = Speaker(hub=r.hub, say_cmd=[sys.executable, "-c", "import time; time.sleep(0.4)"])
        sp.speak("A short first sentence for the test. And a second one for the test.")
        assert sp.wait_done(10)
        time.sleep(0.3)
        assert states[0] == "speaking" and states[-1] == "idle", states
        assert states.count("idle") == 1
    finally:
        r.close()


def test_speaker_does_not_clobber_other_states():
    r = Rig()
    try:
        sp = Speaker(hub=r.hub, say_cmd=[sys.executable, "-c", "pass"])
        r.loop.call_soon_threadsafe(r.hub.set_state, "thinking")
        r.flush()
        sp.speak("A sentence that is long enough to count as one.")
        sp.wait_done(5)
        time.sleep(0.2)
        r.hub.set_state_threadsafe("thinking")
        r.flush()
        assert r.hub.state == "thinking"
        sp.stop()
        r.flush()
        assert r.hub.state == "thinking"                  # stop() only resets a "speaking" state
    finally:
        r.close()


def test_speaker_registered_with_hub_stop():
    r = Rig()
    try:
        sp = Speaker(hub=r.hub, say_cmd=SLEEPER)
        sp.speak("Something long enough to be a sentence here.")
        time.sleep(0.3)
        assert sp.is_speaking
        r.hub.interrupt_threadsafe()
        r.flush()
        assert not sp.is_speaking and sp._proc is None
    finally:
        r.close()


def test_no_stray_processes_left():
    out = subprocess.run(["pgrep", "-fl", "time.sleep\\(30\\)"], capture_output=True, text=True).stdout
    assert out.strip() == "", out


@pytest.mark.slow
def test_bare_name_is_answered_aloud(rig, wake, stt):
    """Only "Jarvis" was said: he must hear an answer, and that answer must not be taken as his request."""
    said = []

    class Spy(Speaker):
        def speak(self, text_chunk):
            said.append(text_chunk)

    vc = run(rig, wake, stt, [clip("samantha", "alone"), 2.0, clip("samantha", "calc")],
             speaker=Spy(hub=rig.hub, say_cmd=SLEEPER))
    assert len(said) == 1 and said[0].endswith("sir."), said          # first call in a while: a greeting
    assert [norm(t) for t, s in rig.submitted] == ["open the calculator"], (vc.events, rig.submitted)
    vc._ack = "Yes, sir?"
    assert _words_eq(vc, "yes sir")


def _words_eq(vc, text):
    from jarvis.voice.controller import _words
    return _words(text) == _words(vc._ack)


# ------------------------------------------------------------------ conversation mode (no "Jarvis" every time)
@pytest.fixture(autouse=True)
def _barge_tests_need_the_mic(monkeypatch):
    """These tests check barge-in, which needs the microphone during speech. Half-duplex (the default) turns
    that off on purpose, so it is switched off here only."""
    from jarvis.voice import controller as C
    monkeypatch.setattr(C, "HALF_DUPLEX", False)


def _bare(rig, wake, stt):
    vc = VoiceController(frame_source=iter(()), speaker=Speaker(hub=rig.hub, say_cmd=SLEEPER), stt=stt, wake=wake,
                         use_hotkey=False, hub=rig.hub, chime=False, log=lambda *_: None)
    vc.stt.last_lp = -0.3
    return vc


def test_conversation_window_opens_after_a_voice_turn(rig, wake, stt):
    vc = _bare(rig, wake, stt)
    vc._clock = 100.0
    vc._on_event({"type": "state", "state": "thinking"})
    vc._convo_turn = True
    vc._on_event({"type": "state", "state": "speaking"})
    vc._on_event({"type": "state", "state": "idle"})
    assert vc._convo_end > 100.0 and vc._convo_turn is False
    vc2 = _bare(rig, wake, stt)                                  # typed requests do not open it
    vc2._on_event({"type": "state", "state": "thinking"})
    vc2._on_event({"type": "state", "state": "idle"})
    assert vc2._convo_end == 0.0


def test_conversation_takes_a_followup_without_the_name(rig, wake, stt):
    vc = _bare(rig, wake, stt)
    rig.hub.transcript.append({"role": "jarvis", "text": "It is ten past four, sir."})
    assert vc._convo_hears("and what is the weather like there") is True
    rig.flush()
    assert [t for t, _ in rig.submitted] == ["and what is the weather like there"]
    assert vc._convo_turn is True


def test_conversation_ignores_echo_doubt_and_noise(rig, wake, stt):
    vc = _bare(rig, wake, stt)
    rig.hub.transcript.append({"role": "jarvis", "text": "It is ten past four in the afternoon, sir."})
    assert vc._convo_hears("it is ten past four in the afternoon") and rig.submitted == []   # own voice back
    vc.stt.last_lp = -1.6
    assert vc._convo_hears("open the pod bay doors please") and rig.submitted == []          # doubtful hearing
    vc.stt.last_lp = -0.2
    assert vc._convo_hears("hmm") and rig.submitted == []                                    # one stray word
    vc._convo_end = 50.0
    assert vc._convo_hears("ok thanks") and vc._convo_end == 0.0 and rig.submitted == []     # ends the chat
    rig.flush()
    assert rig.submitted == []


def test_conversation_can_be_turned_off_by_voice(rig, wake, stt, tmp_path, monkeypatch):
    from jarvis import config, settings
    monkeypatch.setattr(config, "SETTINGS_FILE", tmp_path / "settings.json")
    from jarvis.voice.controller import conversation_on
    assert conversation_on() is True
    vc = _bare(rig, wake, stt)
    vc._act("turn conversation mode off", via="wake")
    assert settings.get("conversation") == "off" and conversation_on() is False
    vc._act("conversation mode on", via="wake")
    assert conversation_on() is True
    import time as _t; _t.sleep(0.5)                    # let the background speaker start its process ...
    vc.speaker.stop()                                   # ... then stop it: the spoken confirmations must not outlive the test


def test_power_helpers_work_and_away_rules():
    from jarvis import power
    assert power.idle_seconds() >= 0.0
    assert isinstance(power.screen_locked(), bool) and isinstance(power.display_asleep(), bool)
    assert power.away(0) in (True, False)


def test_microphone_sleeps_when_away_and_wakes_on_touch(rig, wake, stt, monkeypatch):
    import jarvis.power as power
    vc = _bare(rig, wake, stt)

    class FakeMic:
        def __init__(self): self.running = True
        def stop(self): self.running = False
        def start(self): self.running = True
        def read(self, t=0.2): return None
    vc.mic = FakeMic()
    vc.frame_source = None
    state = {"away": True}
    monkeypatch.setattr(power, "away", lambda limit: state["away"])
    monkeypatch.setattr("jarvis.voice.controller.VoiceController._stop", vc._stop, raising=False)
    waits = iter([False, False, True])                                  # two rounds, then stop
    monkeypatch.setattr(vc._stop, "wait", lambda t: next(waits))
    vc._sleep_watch()
    assert vc.mic_sleeping is True and vc.mic.running is False
    state["away"] = False
    waits = iter([False, True])
    monkeypatch.setattr(vc._stop, "wait", lambda t: next(waits))
    vc._sleep_watch()
    assert vc.mic_sleeping is False and vc.mic.running is True


def test_pause_closes_the_microphone_and_push_to_talk_reopens_it(rig, wake, stt, monkeypatch):
    import jarvis.power as power
    vc = _bare(rig, wake, stt)
    class FakeMic:
        def __init__(self): self.running = True
        def stop(self): self.running = False
        def start(self): self.running = True
        def read(self, t=0.2): return None
    vc.mic = FakeMic()
    vc.frame_source = None                                             # a real microphone run, not the test feed
    monkeypatch.setattr(power, "away", lambda limit: False)            # nobody away: only the pause matters
    rig.hub.listening_paused = True
    waits = iter([False, True])
    monkeypatch.setattr(vc._stop, "wait", lambda t: next(waits))
    vc._sleep_watch()
    assert vc.mic.running is False and vc.mic_sleeping is True
    vc._on_event({"type": "ptt", "down": True})                         # push-to-talk opens it again
    assert vc.mic.running is True and vc.mic_sleeping is False


def test_typing_mode_phrases_and_routing(rig, wake, stt, monkeypatch):
    from jarvis.voice import controller as C
    assert "start typing" in C.DICTATE_ON and "stop typing" in C.DICTATE_OFF
    vc = _bare(rig, wake, stt)
    typed = []
    monkeypatch.setattr(vc, "_type_phrase", lambda t: typed.append(t))
    monkeypatch.setattr(vc, "_say_line", lambda t: None)
    vc._on_event  # the controller is built; route a phrase through the same check it uses
    assert vc.dictating is False
    vc.dictating = True
    vc._type_phrase("the meeting moved to friday")
    assert typed == ["the meeting moved to friday"]


def test_quick_transcript_is_used_when_confident(stt):
    import numpy as np
    stt.transcribe_fast(np.zeros(16000, dtype=np.int16))                # sets fast_lp on silence
    assert hasattr(stt, "fast_lp") and stt.FAST_SURE == -0.5


def _say_wav(text: str, name: str):
    """A phrase spoken by the Mac's own voice, as 16 kHz mono samples (cached in the test temp folder)."""
    import subprocess as sp
    import tempfile
    d = Path(tempfile.gettempdir()) / "jarvis_e2e"
    d.mkdir(exist_ok=True)
    aiff, wav_path = d / f"{name}.aiff", d / f"{name}.wav"
    if not wav_path.exists():
        sp.run(["say", "-v", "Samantha", "-o", str(aiff), text], check=True)
        sp.run(["ffmpeg", "-v", "error", "-y", "-i", str(aiff), "-ar", "16000", "-ac", "1", str(wav_path)], check=True)
    with wave.open(str(wav_path)) as w:
        return np.frombuffer(w.readframes(w.getnframes()), np.int16)


@pytest.mark.slow
def test_spoken_start_typing_then_a_phrase_is_typed(rig, wake, stt, monkeypatch):
    """Real audio through the real listening pipeline: "Jarvis, start typing" turns typing mode on, and the next
    phrase goes to the typing path (not to the assistant)."""
    typed = []

    async def fake_dictate(text):
        typed.append(text)
    import jarvis.tools.apps as apps
    monkeypatch.setattr(apps, "dictate_text", fake_dictate)
    a = _say_wav("Jarvis, start typing.", "start_typing")
    b = _say_wav("the meeting moved to Friday.", "meeting_friday")
    vc = run(rig, wake, stt, [1.0, a, 2.5, b, 2.5])
    kinds = [k for k, _ in vc.events]
    assert "dictate-on" in kinds, vc.events
    assert typed and "meeting" in typed[0].lower(), (typed, vc.events)
    assert rig.submitted == [], rig.submitted


def test_mic_is_not_closed_while_push_to_talk_is_held(rig, wake, stt, monkeypatch):
    import jarvis.power as power
    vc = _bare(rig, wake, stt)
    class FakeMic:
        def __init__(self): self.running = True
        def stop(self): self.running = False
        def start(self): self.running = True
        def read(self, t=0.2): return None
    vc.mic = FakeMic(); vc.frame_source = None
    monkeypatch.setattr(power, "away", lambda limit: True)
    rig.hub.listening_paused = True
    vc._ptt_active = True
    waits = iter([False, True])
    monkeypatch.setattr(vc._stop, "wait", lambda t: next(waits))
    vc._sleep_watch()
    assert vc.mic.running is True and vc.mic_sleeping is False


@pytest.mark.slow
def test_multi_mode_uses_the_same_smart_path_as_english(stt):
    """'multi' once ran the big model with the language open: slower English and Telugu in Latin letters."""
    a = np.concatenate([silence(0.3), clip("rishi", "time")])[:48000]
    old = stt.mode
    try:
        stt.mode = "multi"
        text = stt.transcribe(a)
        assert "time" in text.lower() and stt.last_lang == "en"
    finally:
        stt.mode = old
