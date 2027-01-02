"""The "Charon" voice: Gemini's live model used purely as a text-to-speech engine.

Why this way: the user's Gemini key has no plain text-to-speech model, but the live model that
gave the earlier assistant its voice will read text aloud word for word when told to. Measured:
first sound about 0.6 s after sending a sentence, and questions are read, not answered.

Same public API as tts.Speaker (speak / stop / is_speaking / wait_done / speaking_until), and the
same guarantees: speech starts with the first sentence and stop() silences it mid-word (the
playback buffer is emptied; the next audio callback, ~20 ms later, plays silence).

If the live model is slow or fails, that sentence falls back to the macOS `say` voice.
"""
from __future__ import annotations

import asyncio
import os
import subprocess
import threading
import time

from .. import config, voices
from ..core import hub
from . import audio
from .tts import Speaker

RATE = 24000                        # the live model sends 24 kHz mono 16-bit audio
FIRST_AUDIO_TIMEOUT = 3.0           # no sound by then -> use `say` for this sentence
MAX_TURNS = 40                      # reconnect now and then so the session stays small
READER = ("You are a text-to-speech engine. The user sends text. Read it aloud EXACTLY as written, "
          "word for word, in the language it is written in (English, Telugu, Hindi or a mix), in a calm, precise, quietly confident English butler manner with a touch "
          "of dry wit. Never answer, never add, never skip, never comment. If the text is a "
          "question, read the question aloud; do not answer it. You are ONE person with ONE voice: "
          "every line in the same low pitch, the same steady pace, the same accent and the same calm "
          "mood as the line before. Never act out the text, never whisper, shout, sing or change character. "
          "When the text is Telugu, speak it the way people really talk in Telugu today in Andhra and Telangana: "
          "relaxed, everyday spoken Telugu (the language of friends and family, not the bookish, formal, "
          "newsreader or classical style), with natural rhythm and modern pronunciation. English words inside a "
          "Telugu sentence (phone, mail, battery, ticket) are said as plain English words, the way Telugu "
          "speakers say them. Hindi gets the same treatment: everyday spoken Hindi.")
SEED = 7                            # the same seed for every session
TEMPERATURE = None                  # left alone: a low value made it repeat words and trail off (measured)
OUT_STALL = 3.0                     # sound is waiting and the output took none of it for this long: the output is dead
STREAM_STALL = 12.0                 # nothing left to play and the stream neither sends nor ends (its end comes 4-5 s late)
RETRY_AUDIO_TIMEOUT = 5.0           # second try, on a fresh session, before the Mac voice is used at all


_SCRIPT_VOICES = (("\u0c00", "\u0c7f", "Geeta"), ("\u0900", "\u097f", "Lekha"))      # Telugu, Hindi


class _MacVoice(Exception):
    """Not an error: this text goes straight to the Mac voice."""


def mac_voice_for(text: str) -> str:
    """A Mac voice that can read this script, or '' when the usual one will do."""
    for lo, hi, name in _SCRIPT_VOICES:
        if sum(lo <= c <= hi for c in text) >= 2:
            return name
    return ""


def indic_quick() -> bool:
    """False (the default): Telugu and Hindi are spoken by the Gemini voice. True only when he chose "quick" in settings: the
    Mac's own voices (Geeta, Lekha), which start at once but sound robotic (he said: like an old woman crying)."""
    from jarvis import settings
    return settings.get("indic_voice", "natural") == "quick"


def mac_pcm(text: str, voice: str = "") -> bytes:
    """The text read by a Mac voice, as 24 kHz mono 16-bit sound ready for the speaker's buffer. Raises if it cannot."""
    import subprocess
    import tempfile
    import wave
    name = voice or mac_voice_for(text) or config.TTS_VOICE
    with tempfile.TemporaryDirectory() as d:
        out = f"{d}/v.wav"
        cmd = ["say"] + (["-v", name] if name else []) + ["-o", out, "--file-format=WAVE", "--data-format=LEI16@24000", "--", text]
        subprocess.run(cmd, check=True, timeout=20, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        with wave.open(out) as w:
            pcm = w.readframes(w.getnframes())
    # A Mac without the data for this script's voice says nothing is wrong and makes a fraction of a second of sound.
    # Real speech takes about 0.05 s a sign or more.
    if len(pcm) / 48000 < 0.02 * sum(not c.isspace() for c in text):
        raise RuntimeError(f"the Mac voice {name or 'default'} could not read this text (is it installed?)")
    return pcm


def speak_indic(text: str, push, cloud_stream, stopped=lambda: False) -> None:
    """Sound for one sentence in a script Kokoro cannot read, handed to `push(bytes)` as it comes. The Gemini voice streams in
    (`cloud_stream(text, on_chunk)`): the first sound is there in about 1.3 s and the rest arrives faster than it plays.
    If Gemini fails, or sends nothing within CLOUD_LIMIT seconds, the Mac voice reads just this sentence. If he chose "quick",
    the Mac voice is used at once. `stopped()` true means he cut the reply off: leave at once, the next one is waiting.
    On the local model it is always the Mac voice: the words must not go to Google."""
    if hub.provider == "local":
        push(mac_pcm(text))
        return
    if indic_quick():
        try:
            push(mac_pcm(text))
            return
        except Exception as e:  # noqa: BLE001
            print(f"[voice] Mac voice could not read it ({e!r}); using Gemini")
    import concurrent.futures as cf
    got, alive = [], [True]

    def on_chunk(b: bytes) -> None:
        if alive[0]:
            got.append(len(b))
            push(b)
    ex = cf.ThreadPoolExecutor(1)
    try:
        fut, end = ex.submit(cloud_stream, text, on_chunk), time.monotonic() + CLOUD_LIMIT
        while not cf.wait([fut], timeout=0.05).done and time.monotonic() < end:
            if stopped():
                return
        fut.result(timeout=0)
        return
    except Exception as e:  # noqa: BLE001
        print(f"[voice] Gemini voice stopped on this sentence ({type(e).__name__}); "
              + ("the part that arrived is kept" if got else "using the Mac voice"))
    finally:
        alive[0] = False                     # a late chunk from a request we gave up on must not play
        ex.shutdown(wait=False)
    if not got and not stopped():
        push(mac_pcm(text))


OFF_ON_LOCAL = "the Gemini voice is off on the local model"
CLOUD_LIMIT = 9.0                    # seconds the Gemini voice may take for one sentence (normally about 3)


def other_script(text: str) -> bool:
    """Text Kokoro cannot read (Telugu, Hindi, Arabic, Chinese, ...): it has English-only phonemes."""
    return sum(1 for c in text if ord(c) > 0x2FF and c not in "\u2018\u2019\u201c\u201d\u2013\u2014\u2026\u20b9") >= 2


def live_config():
    from google.genai import types
    return types.LiveConnectConfig(
        response_modalities=["AUDIO"], temperature=TEMPERATURE, seed=SEED,
        system_instruction=types.Content(parts=[types.Part(text=READER)]),
        speech_config=types.SpeechConfig(voice_config=types.VoiceConfig(
            prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voices.gemini_voice()))))


async def render(text: str, model: str | None = None, on_chunk=None) -> bytes:
    """One line read aloud, returned as 24 kHz mono 16-bit sound. Nothing is played here. `on_chunk(bytes)` is called with
    each piece of sound the moment it arrives, so a speaker can start playing at once. It stops at `generation_complete`:
    measured, the sound is all there 4 to 5 seconds before `turn_complete` arrives (which only comes when it would finish playing)."""
    if hub.provider == "local":
        raise RuntimeError(OFF_ON_LOCAL)
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=os.getenv("GEMINI_API_KEY", ""), http_options=types.HttpOptions(api_version="v1beta"))
    last = None
    for m in ([model] if model else config.CHARON_MODELS):
        try:
            out = bytearray()
            async with client.aio.live.connect(model=m, config=live_config()) as s:
                await s.send_client_content(turns=types.Content(role="user", parts=[types.Part(text=text)]), turn_complete=True)
                async for msg in s.receive():
                    sc = msg.server_content
                    if sc and sc.model_turn:
                        for part in sc.model_turn.parts or []:
                            if part.inline_data and part.inline_data.data:
                                out.extend(part.inline_data.data)
                                if on_chunk:
                                    on_chunk(part.inline_data.data)
                    if sc and (sc.turn_complete or getattr(sc, "generation_complete", False)):
                        break
            if out:
                return bytes(out)
        except Exception as e:  # noqa: BLE001
            last = e
    raise last or RuntimeError("no sound came back")


class CharonSpeaker(Speaker):
    def __init__(self, *a, **kw):
        self._buf = bytearray()
        self._level_t = 0.0
        self._buf_lock = threading.Lock()
        self._out = None                    # sounddevice output stream
        self._session = None
        self._session_cm = None
        self._turns = 0
        self._model = ""                    # the live model in use; kept, so the voice stays the same
        self._aloop = asyncio.new_event_loop()
        threading.Thread(target=self._aloop.run_forever, daemon=True, name="charon-loop").start()
        self._connect_lock = asyncio.Lock()
        self.fallbacks = 0
        super().__init__(*a, **kw)
        self._submit(self._ensure_session())    # warm up so the first reply is not delayed

    # ------------------------------------------------------------ live session
    def _submit(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self._aloop)

    async def _ensure_session(self):
        async with self._connect_lock:
            if hub.provider == "local":
                await self._close_session()
                raise RuntimeError(OFF_ON_LOCAL)
            if self._session is not None and self._turns < MAX_TURNS:
                return self._session
            await self._close_session()
            from google import genai
            from google.genai import types
            client = genai.Client(api_key=os.getenv("GEMINI_API_KEY", ""),
                                  http_options=types.HttpOptions(api_version="v1beta"))
            cfg = live_config()
            last = None
            # The model that worked last goes first: two models do not sound quite alike, and
            # hopping between them is heard as the voice changing.
            models = sorted(config.CHARON_MODELS, key=lambda m: m != self._model)
            for model in models:
                try:
                    cm = client.aio.live.connect(model=model, config=cfg)
                    self._session = await asyncio.wait_for(cm.__aenter__(), 8)
                    self._session_cm, self._turns = cm, 0
                    if self._model and model != self._model:
                        print(f"[voice] voice model changed: {self._model} -> {model}")
                    self._model = model
                    return self._session
                except Exception as e:  # noqa: BLE001
                    last = e
            raise last or RuntimeError("no live model")

    async def _close_session(self):
        cm, self._session, self._session_cm = self._session_cm, None, None
        if cm is not None:
            try:
                await asyncio.wait_for(cm.__aexit__(None, None, None), 3)
            except Exception:
                pass

    async def _reset_session(self):
        """After a stop the model is still mid-sentence: drop that session and warm a fresh one."""
        async with self._connect_lock:
            await self._close_session()
        try:
            await self._ensure_session()
        except Exception:
            pass

    async def _synth(self, gen: int, text: str, got_audio: threading.Event):
        from google.genai import types
        s = await self._ensure_session()
        self._turns += 1
        await s.send_client_content(turns=types.Content(role="user", parts=[types.Part(text=text)]),
                                    turn_complete=True)
        async for m in s.receive():
            if gen != self._gen:
                return
            sc = m.server_content
            if sc and sc.model_turn:
                for p in sc.model_turn.parts or []:
                    if p.inline_data and p.inline_data.data:
                        with self._buf_lock:
                            if gen == self._gen:
                                self._buf.extend(p.inline_data.data)
                        got_audio.set()
            if sc and sc.turn_complete:
                return

    # ------------------------------------------------------------ playback
    def _cb(self, outdata, frames, time_info, status):
        need = frames * 2
        with self._buf_lock:
            chunk = bytes(self._buf[:need])
            del self._buf[:need]
        if len(chunk) < need:
            chunk += b"\x00" * (need - len(chunk))
        outdata[:] = chunk
        # Loudness of what is being spoken, for the dashboard's moving core (about 16 times a second).
        now = time.time()
        if now - self._level_t > 0.06:
            self._level_t = now
            try:
                import array
                peak = max((abs(v) for v in array.array("h", chunk)), default=0)
                self.hub.emit_threadsafe("level", source="voice", v=round(min(1.0, peak / 14000.0), 3))
            except Exception:
                pass

    def _open_out(self) -> bool:
        if self._out is not None:
            return True
        try:
            self._out = audio.open_output(samplerate=RATE, channels=1, dtype="int16", blocksize=480, callback=self._cb)
            return True
        except Exception as e:  # noqa: BLE001
            print(f"[voice] speaker open failed: {e}")
            self._out = None
            return False

    def _close_out(self, now: bool = False) -> None:
        out, self._out = self._out, None
        if out is not None:
            audio.close_output(out, now)

    def _play_out(self, gen: int, fut=None, until_next: bool = False) -> bool:
        """Wait until the sound (and `fut`, the stream bringing it) is finished, he stops it, or, with until_next, the
        next sentence is waiting. Never for ever: a dead output (its device went away) is opened once more, and if that
        does not play either, or the stream sends nothing more, the rest is dropped and False comes back."""
        left, moved, reopened, n = -1, time.monotonic(), False, 0
        while gen == self._gen:
            now_left = self._buffered()
            if now_left == 0 and (fut is None or fut.done()):
                return True
            if until_next and not self._q.empty():
                return True
            if now_left != left:
                left, moved = now_left, time.monotonic()
            elif time.monotonic() - moved > (OUT_STALL if left else STREAM_STALL):
                self._close_out(now=True)
                if left and not reopened and self._open_out():
                    print("[voice] the sound output stopped; opened it again")
                    reopened, moved = True, time.monotonic()
                    continue
                print("[voice] the sound output does not play" if left else "[voice] the voice stream stopped sending")
                with self._buf_lock:
                    if gen == self._gen:
                        self._buf.clear()
                return False
            time.sleep(0.02)
            n += 1
            # The brain marks itself idle when the TEXT is finished; the voice is often
            # still talking. Keep the dashboard on "speaking" until the sound ends.
            if n % 10 == 0 and self.use_hub and self.hub.state == "idle":
                self._to_speaking()
        return True

    def _first_sound(self, got: threading.Event, gen: int, limit: float) -> bool:
        """Wait for the first sound of a sentence, but no longer than he wants to hear it."""
        end = time.monotonic() + limit
        while gen == self._gen and time.monotonic() < end:
            if got.wait(0.05):
                return True
        return got.is_set()

    def _buffered(self) -> int:
        with self._buf_lock:
            return len(self._buf)

    # ------------------------------------------------------------ API overrides
    def stop(self) -> None:
        was = self.is_speaking
        super().stop()                      # bumps the generation first, so no late chunk is appended
        with self._buf_lock:
            had = len(self._buf) > 0
            self._buf.clear()               # silence within one audio callback
        if had or was:
            self._submit(self._reset_session())

    def _say_fallback(self, gen: int, text: str) -> None:
        voice = mac_voice_for(text) or config.TTS_VOICE
        cmd = ["say"] + (["-v", voice] if voice else []) + ["-r", str(config.TTS_RATE), "--", text]
        try:
            with self._lock:
                if gen != self._gen:
                    return
                self._proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                proc = self._proc
            proc.wait()
        except Exception as e:  # noqa: BLE001
            print(f"[voice] say failed: {e}")
        finally:
            with self._lock:
                self._proc = None

    def _run(self) -> None:
        while True:
            gen, text = self._q.get()
            if gen != self._gen:
                continue
            # Sentences that queued up while the last one played are read as ONE turn, so there
            # is no half-second gap between them. (The first sentence still goes alone, at once.)
            extra = 0
            while True:
                try:
                    g2, t2 = self._q.get_nowait()
                except Exception:
                    break
                if g2 == gen:
                    text += " " + t2
                    extra += 1
                else:                       # he stopped this one and a new reply is here already: read that
                    gen, text, extra = g2, t2, 0
            if extra:
                with self._lock:
                    if gen == self._gen:
                        self._pending = max(1, self._pending - extra)
            self._to_speaking()
            got = threading.Event()
            ok = False
            # the local model, or Telugu and Hindi set to "quick": the Mac voice, and Gemini is not asked
            mac_only = hub.provider == "local" or (indic_quick() and bool(mac_voice_for(text)))
            try:
                if mac_only:
                    raise _MacVoice()
                fut = self._submit(self._synth(gen, text, got))
                if self._first_sound(got, gen, FIRST_AUDIO_TIMEOUT) and gen == self._gen and self._open_out():
                    ok = True
                    self._play_out(gen, fut)                # stream in, then let the tail play out
                    if not fut.done() and gen == self._gen:
                        fut.cancel()
                        self._submit(self._reset_session())
                    elif fut.done() and fut.exception() is not None and gen == self._gen:
                        print(f"[voice] charon stream error: {fut.exception()!r}")
                        self._submit(self._reset_session())
                elif gen == self._gen:
                    fut.cancel()
                    # No sound in time. Do not switch to another voice mid-reply: start a fresh
                    # session and try the same voice once more. Only if that fails too, the Mac voice.
                    try:
                        self._submit(self._reset_session()).result(9)
                    except Exception:
                        pass
                    got = threading.Event()
                    fut = self._submit(self._synth(gen, text, got))
                    if self._first_sound(got, gen, RETRY_AUDIO_TIMEOUT) and gen == self._gen and self._open_out():
                        ok = True
                        self._play_out(gen, fut)
                        if not fut.done() and gen == self._gen:
                            fut.cancel()
                            self._submit(self._reset_session())
                    elif gen == self._gen:
                        fut.cancel()
                        self._submit(self._reset_session())
            except _MacVoice:
                pass
            except Exception as e:  # noqa: BLE001
                print(f"[voice] charon failed: {e!r}")
            if not ok and gen == self._gen:
                with self._buf_lock:
                    self._buf.clear()           # audio of this sentence that never played must not play later
                if not mac_only:
                    self.fallbacks += 1
                    print("[voice] Charon voice not available for this sentence - using the Mac voice")
                self._say_fallback(gen, text)
            drained = False
            with self._lock:
                if gen == self._gen:
                    self._pending = max(0, self._pending - 1)
                    if self._pending == 0:
                        self._idle.set()
                        self.speaking_until = time.time() + 0.4
                        drained = True
            if drained or gen != self._gen:
                self._close_out()               # also after an interrupt: no idle stream, no level events
            if drained:
                self._to_idle()
