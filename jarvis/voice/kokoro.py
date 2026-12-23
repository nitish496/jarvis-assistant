"""The steady voice: Kokoro, a small speech model that runs on this Mac.

Why: the Gemini live voice ("Charon") does not hold one voice. Measured on eight short lines in
one session, its pitch moved between 95 and 188 Hz, and it is heard as the voice changing. Kokoro
gives the same speaker every time (the same lines: 144-157 Hz), works with no internet, and sends
no text anywhere. About four seconds of speech are made per second, so the first sentence starts
in well under a second.

Same public API as tts.Speaker. Playback (and stop() silencing it mid-word) is the buffer and
audio callback of CharonSpeaker, used as they are.
"""
from __future__ import annotations

import threading
import time

import numpy as np

from .. import config, light
from . import charon
from .charon import RATE, CharonSpeaker
from .tts import Speaker, split_sentences

_model = None
_last_use = 0.0
_model_lock = threading.Lock()


def ready() -> bool:
    d = config.KOKORO_DIR
    if not ((d / "kokoro-v1.0.onnx").exists() and (d / "voices-v1.0.bin").exists()):
        return False
    try:
        import kokoro_onnx  # noqa: F401
        return True
    except Exception:
        return False


def model():
    global _model, _last_use
    with _model_lock:
        _last_use = time.time()
        if _model is None:
            import onnxruntime as ort
            from kokoro_onnx import Kokoro
            o = ort.SessionOptions()
            o.intra_op_num_threads = light.threads()
            o.inter_op_num_threads = 1
            # Waiting threads sleep instead of spinning. Measured: a tenth less work (a fifth with two threads).
            o.add_session_config_entry("session.intra_op.allow_spinning", "0")
            net = ort.InferenceSession(str(config.KOKORO_DIR / "kokoro-v1.0.onnx"), o, providers=["CPUExecutionProvider"])
            _model = Kokoro.from_session(net, str(config.KOKORO_DIR / "voices-v1.0.bin"))
        return _model


def unload_idle(idle_seconds: float = 20 * 60, now: float | None = None) -> bool:
    """Light mode only: give half a gigabyte back after a long quiet time. The next sentence loads it again (about 1 s)."""
    global _model
    with _model_lock:
        if _model is None or (now or time.time()) - _last_use < idle_seconds or not light.on():
            return False
        _model = None
    import gc
    gc.collect()
    return True


def render(text: str) -> bytes:
    """One piece of text as 24 kHz mono 16-bit sound. Nothing is played."""
    lang = "en-gb" if config.KOKORO_VOICE.startswith("b") else "en-us"
    a, sr = model().create(text, voice=config.KOKORO_VOICE, speed=config.KOKORO_SPEED, lang=lang)
    if sr != RATE:                                   # Kokoro gives 24 kHz; kept right if that ever changes
        a = np.interp(np.arange(0, len(a), sr / RATE), np.arange(len(a)), a)
    return (np.clip(a, -1, 1) * 32767).astype(np.int16).tobytes()


def cloud_render(text: str, on_chunk=None) -> bytes:
    """A sentence Kokoro cannot read (Telugu, Hindi, ...): made by the cloud voice instead, which can. `on_chunk` gets the
    sound as it arrives. If that is not available this raises, and the Mac's own voice for that script reads it."""
    import asyncio
    return asyncio.run(charon.render(text, on_chunk=on_chunk))


class KokoroSpeaker(CharonSpeaker):
    def __init__(self, *a, **kw):
        self._buf = bytearray()
        self._level_t = 0.0
        self._buf_lock = threading.Lock()
        self._out = None
        self.fallbacks = 0
        Speaker.__init__(self, *a, **kw)             # not Charon's: no Gemini session is opened
        threading.Thread(target=self._warm, daemon=True, name="kokoro-warm").start()

    def _warm(self) -> None:
        try:
            render("Ready.")                         # load the model now, so the first reply is not late
        except Exception as e:  # noqa: BLE001
            print(f"[voice] Kokoro voice did not load: {e!r}")

    def stop(self) -> None:
        Speaker.stop(self)                           # new generation first, so a sentence being made cannot add sound
        with self._buf_lock:
            self._buf.clear()                        # silence within one audio callback

    def _run(self) -> None:
        while True:
            gen, text = self._q.get()
            if gen != self._gen:
                continue
            self._to_speaking()
            ok = False
            try:
                for sent in split_sentences(text) or [text]:
                    if gen != self._gen:
                        break
                    def push(pcm, gen=gen):
                        with self._buf_lock:
                            if gen == self._gen:
                                self._buf.extend(pcm)
                        if gen == self._gen and not self._open_out():
                            raise RuntimeError("no sound output")
                    if charon.other_script(sent):
                        charon.speak_indic(sent, push, cloud_render, lambda: gen != self._gen)         # streams in: the first sound is there at about 1.3 s
                    else:
                        push(render(sent))
                    ok = True
                # Play out only when nothing else is waiting: the next sentence is made while this one sounds.
                self._play_out(gen, until_next=True)
            except Exception as e:  # noqa: BLE001
                print(f"[voice] kokoro failed: {e!r}")
            if not ok and gen == self._gen:
                self.fallbacks += 1
                print("[voice] Kokoro voice not available for this sentence - using the Mac voice")
                if self._out is not None:
                    self._play_out(gen)                  # the sentence before it is still sounding: let it finish
                else:
                    with self._buf_lock:
                        self._buf.clear()                # nothing plays this: it must not wait there for ever
                self._say_fallback(gen, text)
            drained = False
            with self._lock:
                if gen == self._gen:
                    self._pending = max(0, self._pending - 1)
                    if self._pending == 0:
                        drained = True
            if drained:
                self._play_out(gen)                      # let the last words finish
                with self._lock:
                    if gen == self._gen and self._pending == 0:
                        self._idle.set()
                        self.speaking_until = time.time() + 0.4
                    else:
                        drained = False
            if drained or gen != self._gen:              # finished, or stopped: give the sound output back
                self._close_out()
            if drained:
                self._to_idle()
