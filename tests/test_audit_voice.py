"""Audit fixes in the voice package: model cache, Charon stop/close/fallback, typing timeout, TTS stop race."""
import sys
import threading
import time
import types
from concurrent.futures import Future

import pytest

from jarvis.voice import charon, tts
from jarvis.voice.stt import STT


def test_stt_keeps_both_models(monkeypatch):
    pytest.importorskip("mlx", reason="speech-to-text runs on Apple Silicon only")
    loads = []

    class MH:
        model = None
        model_path = None

    mod = types.ModuleType("mlx_whisper.transcribe")
    mod.ModelHolder = MH
    mod.load_model = lambda path, dtype=None: (loads.append(path), object())[1]
    mx = types.ModuleType("mlx.core")
    mx.float16 = "f16"
    monkeypatch.setitem(sys.modules, "mlx_whisper.transcribe", mod)
    monkeypatch.setitem(sys.modules, "mlx.core", mx)
    s = STT("a-repo")
    for repo in ("a-repo", "b-repo", "a-repo", "b-repo", "a-repo"):
        m = s._use_model(repo)
        assert MH.model is m and MH.model_path == repo
    assert loads == ["a-repo", "b-repo"]
    other = []
    t = threading.Thread(target=lambda: other.append(s._use_model("a-repo")))
    t.start(); t.join()
    assert loads == ["a-repo", "b-repo", "a-repo"]       # another thread gets its own copy


class FakeSpeaker(charon.CharonSpeaker):
    def __init__(self):                       # skip the worker thread and Gemini
        self._buf = bytearray()
        self._buf_lock = threading.Lock()
        self._lock = threading.Lock()
        self._gen = 0
        self._pending = 0
        self._q = __import__("queue").Queue()
        self._proc = None
        self._idle = threading.Event()
        self.speaking_until = 0.0
        self.use_hub = False
        self.submitted = []
        self._out = None

    def _submit(self, coro):
        coro.close()
        self.submitted.append(1)
        return Future()


def test_charon_stop_bumps_gen_before_clearing(monkeypatch):
    sp = FakeSpeaker()
    sp._buf.extend(b"abcd")
    seen = []
    monkeypatch.setattr(tts.Speaker, "stop", lambda self: seen.append(len(self._buf)))
    sp.stop()
    assert seen == [4]                        # parent (generation bump) ran while the buffer still held data
    assert len(sp._buf) == 0


def _drive_run(sp, items):
    """Run CharonSpeaker._run for the queued items, then stop the loop by raising from the empty queue."""
    class Stop(BaseException):
        pass
    real_get = sp._q.get

    def get():
        if sp._q.empty():
            raise Stop
        return real_get()
    sp._q.get = get
    try:
        sp._run()
    except Stop:
        pass


def test_close_out_after_interrupt(monkeypatch):
    sp = FakeSpeaker()
    sp.fallbacks = 0
    closed = []
    sp._close_out = lambda: closed.append(1)
    sp._to_speaking = lambda: None
    sp._to_idle = lambda: None
    monkeypatch.setattr(charon, "indic_quick", lambda: False)
    monkeypatch.setattr(charon, "mac_voice_for", lambda t: None)
    sp._open_out = lambda: True
    sp._synth = lambda gen, text, got: _noop()

    async def _noop():
        return None
    sp._synth = lambda gen, text, got: (got.set(), _noop())[1]
    fut = Future()
    fut.set_result(None)
    sp._submit = lambda coro: (coro.close(), fut)[1]
    sp._buffered = lambda: 0
    sp._gen = 0
    sp._q.put((0, "hi"))

    def interrupt_during_play(*a, **k):
        sp._gen += 1                          # stop() while the sentence plays
    monkeypatch.setattr(charon.time, "sleep", interrupt_during_play)
    sp._buffered = lambda: 1 if sp._gen == 0 else 0
    _drive_run(sp, None)
    assert closed == [1]


def test_fallback_clears_stale_audio(monkeypatch):
    sp = FakeSpeaker()
    sp.fallbacks = 0
    sp._to_speaking = lambda: None
    sp._to_idle = lambda: None
    sp._close_out = lambda: None
    monkeypatch.setattr(charon, "indic_quick", lambda: False)
    monkeypatch.setattr(charon, "mac_voice_for", lambda t: None)
    sp._open_out = lambda: False              # speaker cannot be opened
    sp._reset_session = lambda: _noop()

    async def _noop():
        return None

    def synth(gen, text, got):
        sp._buf.extend(b"stale-audio")
        got.set()
        return _noop()
    sp._synth = synth
    fut = Future()
    fut.set_result(None)
    sp._submit = lambda coro: (coro.close(), fut)[1]
    seen = []
    sp._say_fallback = lambda gen, text: seen.append(bytes(sp._buf))
    sp._q.put((0, "hi"))
    _drive_run(sp, None)
    assert seen == [b""] and len(sp._buf) == 0


def test_type_phrase_cancels_on_timeout(monkeypatch):
    from jarvis.tools import apps
    from jarvis.voice.controller import VoiceController
    fut = Future()
    cancelled = []
    fut.cancel = lambda: cancelled.append(1) or True
    import asyncio
    monkeypatch.setattr(asyncio, "run_coroutine_threadsafe", lambda c, l: (c.close(), fut)[1])
    vc = VoiceController.__new__(VoiceController)
    vc.hub = types.SimpleNamespace(loop=object())
    vc.log = lambda *a, **k: None
    vc._decide = lambda *a, **k: None
    said = []
    vc._say_line = said.append
    monkeypatch.setattr(Future, "result", lambda self, timeout=None: (_ for _ in ()).throw(TimeoutError()))
    vc._type_phrase("hello")
    assert cancelled == [1] and said


def test_tts_stop_before_speaking_flip_goes_idle(monkeypatch):
    class P:
        def wait(self, timeout=None):
            return 0

        def poll(self):
            return 0
    monkeypatch.setattr(tts.subprocess, "Popen", lambda *a, **k: P())
    t = tts.Speaker(use_hub=False, say_cmd=["true"])
    calls = []
    t._to_idle = lambda: calls.append("idle")

    def flip():
        t._gen += 1                           # stop() lands between Popen and the state flip
        t._pending = 0
    t._to_speaking = flip
    t._pending = 1
    t._q.put((t._gen, "hello"))
    for _ in range(100):
        if calls:
            break
        time.sleep(0.02)
    assert calls == ["idle"]
