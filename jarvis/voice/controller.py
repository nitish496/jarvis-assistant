"""VoiceController: mic -> segmenter -> wake gate -> local STT -> hub.

Safety rule: speech is acted on ONLY when
  (a) push-to-talk is active (Option+Space or the dashboard mic button), or
  (b) the wake word "Jarvis" is the first word of what was said, or
  (c) it is the next utterance (within 6 s) after a bare "Jarvis" - and only when no media is
      playing and Jarvis is not speaking.
Everything else (songs, TV, people nearby) is dropped without being sent anywhere.

Threads:  mic callback (audio.py) -> frame loop (segmenter, wake scoring, barge-in)
          -> utterance queue -> STT worker (Whisper + decision) -> hub.*_threadsafe.
The asyncio loop is never touched except through call_soon_threadsafe.
"""
from __future__ import annotations

import collections
import os
import queue
import re
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import Callable, Iterable, Optional

import numpy as np

from ..core import hub as _hub
from . import media
from .audio import FRAME, RATE, MicStream
from .. import config, light
from . import stt as _stt
from .tts import Speaker
from .wake import WakeWord, drop_trailing_wake, strip_wake, wake_anywhere

# ---- tunables. Chosen from measurements (tests/test_voice.py::test_measure_wake_scores prints them):
#   wake-model peak in the first 1.5 s of speech, synthetic `say` voices (Samantha / Daniel / Rishi-India):
#     "Jarvis ..." clips    : Samantha 0.997-0.999, Daniel 0.02-0.997, Rishi 0.022-0.997 (cold-start: 0.003)
#     ordinary sentences    : <= 0.0004 (18 clips); wake word only mid-sentence: <= 0.0004 in that window
#   Live, `say` through the Mac speakers into the Mac mic: wake phrase 0.009, ordinary sentence 0.0008-0.001.
#   The model is quite voice/alignment sensitive for non-US voices, so thresholds are deliberately low.
#   Whisper costs ~0.05 s per clip, so the pre-filter only saves work during music - it is NOT the gate.
#   The real gate is "transcript starts with the wake word".
PREFILTER = 0.002           # wake peak needed before Whisper runs (quiet room)  - 5x above non-wake max
PREFILTER_BUSY = 0.005      # same, while media plays / Jarvis speaks (live speaker->mic: wake 0.009, non-wake 0.001)
BARGE_THRESHOLD = 0.15      # stop speech on a wake-model hit while speaking
BARGE_FRAMES = 4            # ... and only when the hit lasts 4 frames (320 ms): a single "zzz" burst cut Jarvis mid-sentence
SILENCE_FRAMES = 12         # 12 x 80 ms ~ 1 s of silence ends a short command (15 broke the wake-then-command tests)
SILENCE_FRAMES_LONG = 20    # ~1.6 s once he has talked for a while: people pause mid-instruction
LONG_UTT_FRAMES = 30        # ~2.4 s of talk counts as a longer instruction
MAX_FRAMES = 375            # 30 s
SILENCE_FRAMES_QUICK = 8    # 640 ms: speech not aimed at Jarvis (background talk, cutting in over him)
MAX_FRAMES_QUICK = 150      # 12 s: same; short pieces keep a later "Jarvis" at the start of one
PTT_TAIL = 5                # frames (0.4 s) still taken after push-to-talk is released, whatever else can be heard
PREROLL = 8                 # frames kept from before speech onset
FIRST_WINDOW = 19           # ~1.5 s
FOLLOWUP_SECONDS = 6.0
ACK_EXTRA = 4.0             # more time to start talking when Jarvis answered the call aloud first
DICTATE_ON = {"start typing", "start dictation", "type for me", "typing mode on", "start typing mode"}
DICTATE_OFF = {"stop typing", "stop dictation", "typing mode off", "stop typing mode", "end typing"}
CONVO_SECONDS = 120.0        # after a reply, he can keep talking without the name for 2 minutes (was 25 s: the name every few sentences hurt)
CONVO_COOLDOWN = 0.7        # ... starting a moment after Jarvis stops, so his own voice is not taken as an answer
CONVO_MIN_LP = -1.0         # ... and only for speech Whisper is fairly sure of: unsure talk without the name is ignored (keeps false wakes out)
GREET_AFTER = 1800.0        # a bare "Jarvis" after this long a gap gets a greeting, not just "Yes, sir?"
ACKS = ("Yes, sir?", "I'm here, sir.", "Go ahead, sir.", "Listening, sir.")
PROBE_FRAMES = 30           # 2.4 s window checked for the wake word while Jarvis talks
PROBE_EVERY = 5             # ... every ~0.4 s (quicker stop when he talks over Jarvis; each check is small)
PROBE_EVERY_LIGHT = 15      # ... every 1.2 s in light mode. The window is longer than that, so no word falls between two checks
PROBE_MIN = 10
MIN_SPEECH_FRAMES = 3
# Natural cut-in: while Jarvis talks, a clear voice that is clearly louder than the speaker's own echo
# stops him at once, with no name needed (like cutting in on a person mid-sentence).
CUT_FRAMES = 3              # 3 x 80 ms = 240 ms of sustained voice before he stops
CUT_RATIO = 2.2             # the voice must be this many times louder than the echo of his own speech
ECHO_ALPHA = 0.1            # how fast the echo level follows his own voice
CUT_IN = os.getenv("JARVIS_CUTIN", "0").strip().lower() in ("1", "on", "true", "yes")   # off by default: it fired on his own echo and he answered himself; JARVIS_CUTIN=1 turns it on
MIN_RMS = 150.0             # absolute energy floor for "speech"
LOUD_RUN_FRAMES = 125       # 10 s of unbroken sound = music/TV, even if pmset did not notice
ACOUSTIC_BUSY_SECONDS = 30.0
FRAME_SECONDS = FRAME / RATE
DEBUG = bool(os.getenv("JARVIS_VOICE_DEBUG"))

STOP_SET = {"stop", "wait", "cancel", "quiet", "enough", "be quiet", "shut up", "hold on", "pause",
            "ఆపు", "ఆపండి", "ఆగు", "ఆగండి", "ఆపేయ్", "ఆపేయండి", "చాలు", "స్టాప్", "స్టాప", "వెయిట్", "సైలెంట్", "ఆపు ఆపు",
            "रुको", "रुकिए", "बस", "चुप", "बंद करो", "रुक जाओ", "रुको रुको"}
STOP_FILLER = {"please", "now", "it", "jarvis", "talking", "that", "thats", "that's", "is", "up", "ok",
               "okay", "thanks", "thank", "you", "for", "a", "second", "moment", "just"}
from jarvis.core import NO_WORDS as NO, YES_WORDS as YES  # noqa: F401 - the shared lists, also under the voice names


END_CONVO = re.compile(r"^(?:ok(?:ay)?[ ,.]*)?(?:thanks?(?: you| a lot)?|thank you|that'?s all|that is all|never ?mind|"
                       r"stop listening|bye|goodbye|good night|that'?ll do|ధన్యవాదాలు|థాంక్స్|థ్యాంక్స్|సరే చాలు|అంతే|धन्यवाद|शुक्रिया|बस इतना ही|शुभ रात्रि)[ ,.!]*(?:jarvis|sir)?[ ,.!]*$", re.I)
CONVO_ONE_WORD = {"yes", "no", "stop", "pause", "play", "next", "previous", "continue", "repeat", "louder", "quieter", "mute"}
CONVO_CMD = re.compile(r"\b(?:conversation|continuous|hands[- ]?free) mode\b", re.I)
_CONVO_ON = re.compile(r"\b(?:on|start|enable|resume)\b", re.I)
_CONVO_OFF = re.compile(r"\b(?:off|stop|disable|end|exit|leave)\b", re.I)
_NOT_A_COMMAND = re.compile(r"^\W*(?:what|whats|is|are|was|how|why|when|which|who|does|do|did|should)\b|"
                            r"\b(?:don'?t|not|never)\b", re.I)


def convo_switch(text: str) -> Optional[bool]:
    """True or False when he says to turn conversation mode on or off. None for anything else, a question about it
    ("is conversation mode on?") above all: the model answers that."""
    text = text.replace("\u2019", "'")
    if not CONVO_CMD.search(text) or len(text.split()) > 8 or _NOT_A_COMMAND.search(text):
        return None
    if text.rstrip().endswith("?") and not re.match(r"\W*(?:(?:can|could|will|would) you|please)\b", text, re.I):
        return None
    on, off = bool(_CONVO_ON.search(text)), bool(_CONVO_OFF.search(text))
    return on if on != off else None


def conversation_on() -> bool:
    from .. import settings
    return settings.get("conversation", "on") != "off"


def _norm_word(text: str) -> str:
    return re.sub(r"[^a-z]+", "", text.lower())


def probe_is_echo(text: str, said: set[str]) -> bool:
    """A barge-in probe that is really Jarvis's own sentence coming back through the mic: most of its words are in
    the words he is saying now. Only longer phrases count, so a short real \"Jarvis, stop\" still cuts in."""
    mine = set(_words(text))
    return len(mine) >= 3 and bool(said) and len(mine & said) / len(mine) >= 0.6


def _words(text: str) -> list[str]:
    return re.sub(r"[^a-z'\u0900-\u0dff\u200c\u200d ]+", " ", text.lower().replace("’", "'")).split()


def greeting_for(hour: int) -> str:
    """The wake-up greeting for the hour: morning only in the morning, and no 'good morning' at 2 am."""
    if 5 <= hour < 12:
        return "Good morning, sir."
    if 12 <= hour < 17:
        return "Good afternoon, sir."
    if 17 <= hour < 21:
        return "Good evening, sir."
    return "Hello, sir."


ECHO_TAIL = 1.5             # seconds after his speech ends in which only a wake word or a cut-in counts
# Half-duplex: while Jarvis talks (and for ECHO_TAIL after), the microphone is not listened to at all. His own voice
# can then never be heard back as a request or a cut-in. Interrupt with Stop all, Esc or Hold to talk.
# JARVIS_HALF_DUPLEX=0 brings the microphone back during speech (with the echo checks above).
HALF_DUPLEX = os.getenv("JARVIS_HALF_DUPLEX", "0").strip().lower() in ("1", "on", "true", "yes")   # off: "Jarvis" must reach the mic during speech


def heard_while_he_spoke(started_speaking: bool, speaking_now: bool, speaking_until: float, now: float, tail: float = ECHO_TAIL) -> bool:
    """True when this sound was captured while Jarvis was talking, or in the short tail after. His own voice, above all
    in Telugu or Hindi where Whisper writes it differently from what he said, cannot be told apart by comparing words,
    so in this window only a wake word or a real cut-in may count."""
    return bool(started_speaking or speaking_now or now < speaking_until + tail)


def is_ack_echo(text: str) -> bool:
    """Jarvis's own acknowledgement ("Go ahead, sir.", "Yes, sir?") heard back through the mic. The word "sir" must be in
    it, so a plain "go ahead" from the user still counts as a request."""
    w = set(_words(text))
    if "sir" not in w:
        return False
    return any(len(w & set(_words(a))) / len(w) >= 0.7 for a in ACKS if len(w) >= 2)


def is_stop(text: str) -> bool:
    """A bare stop phrase ("stop", "wait please", "be quiet", "that's enough"). "stop the music" is a
    real request for the brain and is NOT a stop phrase."""
    w = [x for x in _words(text) if x not in STOP_FILLER or x in STOP_SET]
    return bool(w) and " ".join(w) in STOP_SET


def frames_from_audio(a: np.ndarray, lead_silence: float = 1.0, tail_silence: float = 1.2):
    """Yield 1280-sample int16 frames from a file's samples (plus silence around them)."""
    a = np.concatenate([np.zeros(int(lead_silence * RATE), np.int16), a.astype(np.int16),
                        np.zeros(int(tail_silence * RATE), np.int16)])
    n = len(a) // FRAME * FRAME
    for i in range(0, n, FRAME):
        yield a[i:i + FRAME]


def make_speaker(hub):
    """The configured voice: Gemini's Charon (config.TTS_ENGINE == "charon") or the Mac `say` voice."""
    from jarvis import voices
    eng = voices.engine()
    if eng == "kokoro":
        try:
            from . import kokoro
            if kokoro.ready():
                return kokoro.KokoroSpeaker(hub=hub)
            print("[voice] Kokoro voice files or package missing; using the next voice")
        except Exception as e:  # noqa: BLE001
            print(f"[voice] Kokoro voice unavailable ({e!r}); using the next voice")
    if eng in ("charon", "kokoro") and os.getenv("GEMINI_API_KEY"):
        try:
            from .charon import CharonSpeaker
            return CharonSpeaker(hub=hub)
        except Exception as e:  # noqa: BLE001
            print(f"[voice] Charon voice unavailable ({e!r}); using the Mac voice")
    return Speaker(hub=hub)


@dataclass
class Utterance:
    frames: list
    scores: list
    ptt: bool
    busy: bool                  # media playing or Jarvis speaking at some point
    speaking: bool
    t_start: float              # stream clock (seconds of audio seen)
    t_end: float
    barge: bool = False         # cut in while Jarvis was talking: wake word may be mid-transcript
    cut: bool = False           # a natural cut-in (no name needed): answer it as a correction or new request
    his: bool = False           # taken for him talking to Jarvis while it was captured (see _tell_speaking)


class VoiceController:
    def __init__(self, frame_source: Optional[Iterable] = None, speaker: Optional[Speaker] = None,
                 stt: Optional[_stt.STT] = None, wake: Optional[WakeWord] = None, use_hotkey: bool = True,
                 log: Callable[[str], None] = print, hub=None, chime: bool = True):
        self.hub = hub or _hub
        self.log = log
        self.speaker = speaker or make_speaker(self.hub)
        self.stt = stt or _stt.make()
        self._wake = wake
        self._wake_failed = False
        self.frame_source = frame_source            # injectable: any iterable of 1280-sample int16 arrays
        self.use_hotkey = use_hotkey and frame_source is None
        self.chime = chime
        self.mic: Optional[MicStream] = None
        self._mic_lock = threading.Lock()           # the sleep watch and push-to-talk both open and close the mic
        self.hotkey = None
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._uq: "queue.Queue[Optional[Utterance]]" = queue.Queue()
        self.done = threading.Event()               # frame source exhausted AND every utterance handled
        self._ptt_down = False
        self._ptt_active = False                    # held, or latched until its utterance ends
        self._ptt_edge = False                      # just pressed: the frame loop starts a fresh utterance
        self._talk_lock = threading.Lock()          # the three below: is he talking to Jarvis right now?
        self._hearing = False                       # his words are being captured
        self._unjudged = 0                          # ... or wait to be transcribed
        self._told_speaking = False                 # what the hub was told last
        self._followup_t = 0.0                      # stream time at which a bare "Jarvis" was heard
        self._followup_any = False
        self.mic_sleeping = False
        self.dictating = False
        self._convo_end = 0.0                       # stream time at which the last voice turn finished
        self._convo_turn = False                    # a voice request is being answered right now
        self._convo_turn_t = 0.0                    # stream time that request was taken
        self._prev_state = "idle"
        self._ack = ""                              # what was last said in answer to a bare "Jarvis"
        self._ack_n = 0
        self._ack_at = 0.0
        self._clock = 0.0
        self._acoustic_until = 0.0
        self._floor = 60.0
        self.media_override: Optional[bool] = None  # tests
        self.events: list[tuple] = []               # (kind, text) decisions, for tests / live check
        self.on_decision: Optional[Callable[[str, str], None]] = None
        self.on_score: Optional[Callable[[float, float, bool], None]] = None   # (wake score, rms, busy)
        self._unsub = None
        # Barge-in while Jarvis talks: the last ~2.4 s of mic audio is transcribed every ~0.6 s and
        # checked for the wake word. (Measured live: the wake MODEL scored only 0.009-0.08 on real
        # speaker-to-mic audio, far below BARGE_THRESHOLD, so it cannot be the only barge-in path.)
        self._probe_busy = False
        self._said_words: tuple[float, set] = (0.0, set())  # (when, words) of Jarvis's last full reply
        self._said_indic = False                            # his last reply is Telugu/Hindi: the English-only wake probe can't hear it
        self._barge: Optional[tuple] = None         # (frames, clock) set by the worker on a hit
        self.stats = {"utterances": 0, "transcribed": 0, "submitted": 0, "skipped_prefilter": 0}

    # ------------------------------------------------------------ helpers
    @property
    def wake(self) -> Optional[WakeWord]:
        if self._wake is None and not self._wake_failed:
            try:
                self._wake = WakeWord()
            except Exception as e:
                self._wake_failed = True
                self.log(f"[voice] wake model unavailable ({e}); falling back to transcript-only wake word "
                         "(slower, still safe)")
        return self._wake

    @property
    def paused(self) -> bool:
        return bool(self.hub.listening_paused)

    def _sleep_watch(self) -> None:
        """Let the microphone sleep when nobody is at the Mac, and wake it on the first touch."""
        from .. import power
        while not self._stop.wait(1.0):
            if self.mic is None or self.frame_source is not None:
                continue
            if self._ptt_active or self._ptt_down:      # push-to-talk in progress: never close the mic under it
                continue
            if self.mic_sleeping or not getattr(self.mic, "available", True):
                # No frames come, so the stream clock stands still and no window would ever run out by itself: he is
                # not being listened to, and what he says after the microphone is back needs the name again.
                self._end_talk()
                self._tell_speaking(hearing=False)
                if self.hub.state == "listening":
                    self._idle_if_listening()
            try:
                limit = config.MIC_SLEEP_MIN * 60
                # Paused by him (MIC OFF) always closes the microphone: the orange dot must go out.
                away = power.away(limit) or self.paused
                busy = self.speaker.is_speaking or self.hub.state in ("thinking", "speaking") or self.hub.has_pending_permission
                with self._mic_lock:
                    if self._ptt_active or self._ptt_down:      # push-to-talk began meanwhile: leave the mic open
                        continue
                    if away and not self.mic_sleeping and (not busy or self.paused):
                        self.mic_sleeping = True
                        self.mic.stop()
                        self.log("[voice] microphone off (paused by you)" if self.paused else "[voice] microphone asleep (nobody at the Mac)")
                        self.hub.mic_sleeping = True
                        self.hub.emit_threadsafe("mic_sleep", sleeping=True)
                    elif not away and self.mic_sleeping and not self.paused:
                        self.mic_sleeping = False
                        self.mic.start()
                        self.log("[voice] microphone awake")
                        self.hub.mic_sleeping = False
                        self.hub.emit_threadsafe("mic_sleep", sleeping=False)
            except Exception as e:  # noqa: BLE001
                self.log(f"[voice] sleep watch: {e!r}")

    def _media(self) -> bool:
        if self.media_override is not None:
            return self.media_override
        return media.is_media_playing() or self._clock < self._acoustic_until

    def _decide(self, kind: str, text: str = "") -> None:
        self.events.append((kind, text))
        if self.on_decision:
            try:
                self.on_decision(kind, text)
            except Exception:
                pass

    def _on_event(self, ev: dict) -> None:           # runs on the hub loop
        if ev.get("type") == "transcript" and ev.get("role") == "jarvis" and ev.get("final", True):
            self._said_words = (time.time(), set(_words(str(ev.get("text", "")))))   # what Jarvis last said
            from jarvis.voice.charon import other_script
            self._said_indic = other_script(str(ev.get("text", "")))
        if ev.get("type") == "announce":                 # a timer or other unprompted line: say it aloud
            try:
                self.speaker.speak(str(ev.get("text", "")))
            except Exception as e:                       # logged, not swallowed: a reminder must not vanish silently
                self.log(f"[voice] could not say the announcement: {e!r}")
            return
        if ev.get("type") == "stop":                     # the Stop button or Esc ends the talk, as a spoken stop does
            self._end_talk()
        if ev.get("type") == "ptt":
            self.ptt_down() if ev.get("down") else self.ptt_up()
        if ev.get("type") == "state":                    # a voice turn just finished: open the conversation window
            st = ev.get("state")
            if st == "idle" and self._followup_open() and not self.paused:
                self._set_listening()                    # he woke me and is waiting for the request: stay in listening
            if st == "idle" and self._convo_turn and self._prev_state in ("thinking", "speaking"):
                self._convo_turn = False
                self._convo_end = self._clock + CONVO_COOLDOWN
            self._prev_state = st

    def _followup_open(self) -> bool:
        return self._followup_t > 0 and self._clock - self._followup_t <= FOLLOWUP_SECONDS + ACK_EXTRA

    def _end_talk(self) -> None:
        """Close every window in which he may speak without the name."""
        self._convo_turn = False
        self._convo_end = self._followup_t = 0.0

    def _rest_when_done(self) -> None:
        """Back from "listening" to idle once no window for his words is open any more. Reminders and alerts wait for a
        quiet moment, and after a voice turn the state would otherwise stay "listening" until the next sound."""
        if self.hub.state != "listening" or self._ptt_active or self._ptt_down or self._hearing or self._unjudged:
            return
        if not self.paused:
            if self._followup_open():
                return
            if (self._convo_turn or (self._convo_end > 0 and self._clock - self._convo_end <= CONVO_SECONDS)) \
                    and conversation_on():
                return
        self._idle_if_listening()

    def _tell_speaking(self, hearing: Optional[bool] = None, judged: int = 0) -> None:
        """Keep hub.user_speaking right: he is talking to Jarvis (or his words are still being transcribed), so a
        reminder must not talk over him. Background sound does not count, or a TV would hold reminders back."""
        with self._talk_lock:
            if hearing is not None:
                self._hearing = hearing
            self._unjudged = max(0, self._unjudged + judged)
            on = self._ptt_down or self._hearing or self._unjudged > 0
            if on == self._told_speaking:
                return
            self._told_speaking = on
            try:                                 # through the loop, so it comes after a request handed over before it
                self.hub.loop.call_soon_threadsafe(setattr, self.hub, "user_speaking", on)
            except (AttributeError, RuntimeError):   # no loop (tests), or it is closed
                self.hub.user_speaking = on

    def _reopen_conversation(self) -> None:
        """ROOT FIX for "I have to say Jarvis again": the conversation window used to reopen only when the state went
        thinking/speaking -> idle. Quick answers (time, battery, ...) never pass through that, so the window stayed shut.
        Now, once a request is taken and answered and he is quiet, the window reopens and he listens for the next
        request without the name. Checked on every audio frame, so no path can skip it."""
        if not self._convo_turn or not conversation_on():
            return
        if self.speaker.is_speaking or self.hub.state not in ("idle", "listening"):
            return                                       # still answering: wait for the reply to finish
        if self._clock - self._convo_turn_t < 1.2:       # give the answer a moment to start
            return
        self._convo_turn = False
        self._convo_end = self._clock + CONVO_COOLDOWN
        self._set_listening()

    def _idle_if_listening(self) -> None:
        loop = self.hub.loop
        if not loop:
            return

        def cb():
            if self.hub.state == "listening" and not self.hub.busy:
                self.hub.set_state("idle")
        try:
            loop.call_soon_threadsafe(cb)
        except RuntimeError:
            pass

    def _set_listening(self) -> None:
        if not self.hub.has_pending_permission:
            self.hub.set_state_threadsafe("listening")

    # ------------------------------------------------------------ lifecycle
    def _set_ears(self, mode: str) -> str:
        """Switch between English-only hearing and many languages (Telugu, Hindi, ...)."""
        from .. import settings
        from .stt import fetch_multi, multi_ready

        def use(m: str) -> None:
            self.stt.mode = m
            settings.put("ears", m)
            if self.hub.loop:
                self.hub.loop.call_soon_threadsafe(self.hub.ears_changed, m)

        if mode == getattr(self.stt, "mode", "en"):
            return "I am already listening that way."
        if mode == "multi" and not multi_ready():
            def fetch() -> None:
                try:
                    fetch_multi()
                    self.stt._big = True
                    use("multi")
                    self.hub.activity_threadsafe("Other languages are ready: I now understand about a hundred languages")
                except Exception as e:  # noqa: BLE001
                    self.hub.activity_threadsafe(f"Could not fetch the language model: {e}", "error")
            threading.Thread(target=fetch, daemon=True, name="voice-fetch-multi").start()
            size = "two hundred megabytes" if config.STT_ENGINE == "cpu" else "one and a half gigabytes"
            return (f"Fetching my ears for other languages. It is about {size}, so give me a few "
                    "minutes. Typing in any language works already.")
        use(mode)
        return ("I now understand every language I know of, about a hundred, as well as English."
                if mode == "multi" else "English only again.")

    def start(self) -> None:
        """Non-blocking. Safe without a microphone (the mic watcher keeps retrying)."""
        self._stop.clear()
        self.done.clear()
        self._unsub = self.hub.subscribe(self._on_event)
        from .. import settings
        from .stt import multi_ready
        if settings.get("ears") == "multi" and multi_ready():
            self.stt.mode = "multi"
        self.hub.set_ears_handler(self._set_ears, getattr(self.stt, "mode", "en"))
        for target, name in ((self._stt_worker, "voice-stt"), (self._frame_loop, "voice-frames"), (self._sleep_watch, "voice-sleep")):
            t = threading.Thread(target=target, daemon=True, name=name)
            t.start()
            self._threads.append(t)
        if self.frame_source is None:
            self.mic = MicStream(self.log)
            self.mic.start()
        if self.use_hotkey:
            try:
                from .hotkey import Hotkey
                self.hotkey = Hotkey(self._hotkey_down, self._hotkey_up, self.log)
                self.hotkey.start()
            except Exception as e:
                self.log(f"[voice] hotkey unavailable: {e}")

    def stop(self) -> None:
        self._stop.set()
        self._uq.put(None)
        if self._unsub:
            self._unsub()
            self._unsub = None
        if self.mic:
            self.mic.stop()
        if self.hotkey:
            self.hotkey.stop()
        self.speaker.stop()
        self._ptt_down = self._ptt_active = False
        self._tell_speaking(hearing=False)
        for t in self._threads:
            t.join(3)
        self._threads = []

    def wait_done(self, timeout: float = 60) -> bool:
        """Frame-source mode: block until the audio is consumed and all utterances were handled."""
        return self.done.wait(timeout)

    # ------------------------------------------------------------ push-to-talk
    def _cut_off(self) -> None:
        """He speaks over Jarvis to say something (not a Stop): quiet, and drop the running request. But while a
        question waits for his OK only the voice stops: what he is about to say may be the answer, and interrupting
        would refuse it. (Anything that is not an answer still cancels it, in hub.submit.)"""
        self.speaker.stop()
        if not self.hub.has_pending_permission:
            self.hub.interrupt_threadsafe(False)

    def _hotkey_down(self) -> None:
        # Option+Space while Jarvis talks or works: cut it off, then listen.
        if self.speaker.is_speaking or self.hub.busy or self.hub.state in ("speaking", "thinking"):
            self._cut_off()
        self.ptt_down()

    def _hotkey_up(self) -> None:
        self.ptt_up()

    def ptt_down(self) -> None:
        self._ptt_down = True                   # first, so the sleep watch cannot close the mic under it
        self._wake_mic()                        # push-to-talk opens the microphone even when it was asleep
        if self.speaker.is_speaking:
            self.speaker.stop()                 # its own voice must not become the command
        self._ptt_edge = True
        self._ptt_down = True
        self._ptt_active = True
        self._tell_speaking()
        self._set_listening()

    def _wake_mic(self) -> None:
        with self._mic_lock:
            if self.mic is not None and self.mic_sleeping:
                self.mic_sleeping = False
                self.mic.start()
                self.hub.mic_sleeping = False
                self.hub.emit_threadsafe("mic_sleep", sleeping=False)

    def ptt_up(self) -> None:
        self._ptt_down = False                  # _ptt_active stays latched until the utterance ends
        self._tell_speaking()

    # ------------------------------------------------------------ frame loop (segmenter)
    def _frames(self):
        if self.frame_source is not None:
            yield from self.frame_source
            return
        while not self._stop.is_set():
            f = self.mic.read(0.2) if self.mic else None
            if f is not None:
                yield f

    def _frame_loop(self) -> None:
        try:
            self._frame_loop_inner()
        except Exception as e:
            self.log(f"[voice] frame loop crashed: {e!r}")
        finally:
            if self.frame_source is not None:
                self._uq.put(None)              # tell the worker the source is exhausted

    def _frame_loop_inner(self) -> None:
        _ = self.wake                           # load the model on this thread, not the caller's
        preroll: collections.deque = collections.deque(maxlen=PREROLL)
        cur: list = []
        scores: list = []
        in_utt = anchored = False
        utt_barge = False
        probe: collections.deque = collections.deque(maxlen=PROBE_FRAMES)
        probe_n = 0
        silence = speech_frames = loud_run = gap = hot_run = 0
        echo_ref = 0.0                      # level of Jarvis's own voice as the mic hears it
        cut_run = tick = 0
        utt_cut = False
        busy = speaking = utt_ptt = spk = False
        released = 0                        # frames since push-to-talk was let go
        t_start = 0.0
        for fr in self._frames():
            if self._stop.is_set():
                break
            self._clock += FRAME_SECONDS
            self._reopen_conversation()
            tick += 1
            if tick % 6 == 0:                   # twice a second is enough
                self._rest_when_done()
            fr = np.asarray(fr, dtype=np.int16)
            deaf = HALF_DUPLEX and not self._ptt_active and heard_while_he_spoke(
                False, self.speaker.is_speaking, self.speaker.speaking_until, time.time())
            if (self.paused and not self._ptt_active) or deaf:
                preroll.clear()
                cur, scores, in_utt = [], [], False
                self._tell_speaking(hearing=False)
                continue
            if self._ptt_edge:                  # push-to-talk was just pressed: his command starts here
                self._ptt_edge = False
                if not (in_utt and utt_ptt):    # (pressed again within the tail of the last one: it goes on)
                    # What was heard before is not part of it: Jarvis's own voice, a TV. Only a moment of it is kept
                    # when Jarvis was quiet, because people start talking as they press.
                    if spk or speaking and in_utt:
                        preroll.clear()
                    elif in_utt:
                        preroll.clear()
                        preroll.extend(list(zip(cur, scores))[-PREROLL:])
                    cur, scores, in_utt = [], [], False
                    utt_barge = utt_cut = False
                    self._barge = None
                    probe.clear()
                    probe_n = 0
            rms = float(np.sqrt(np.mean(fr.astype(np.float32) ** 2)))
            # Mic loudness for the dashboard core while it is listening (every other frame, ~6 Hz).
            self._lvl_n = getattr(self, "_lvl_n", 0) + 1
            if self._lvl_n % 2 == 0 and self.hub.loop and self.hub.state == "listening":
                try:
                    self.hub.emit_threadsafe("level", source="mic", v=round(min(1.0, rms / 3000.0), 3))
                except Exception:
                    pass
            wk = self.wake
            try:
                # The wake model only needs to see audio with sound in it. Silence cannot contain "Jarvis", and
                # skipping it saves most of the model's work. (While Jarvis speaks or a clip is being gathered,
                # it always runs: barge-in depends on it.)
                quiet = (rms < max(MIN_RMS * 0.6, self._floor * 1.6) and not in_utt and not self._ptt_active
                         and not (self.speaker.is_speaking or time.time() < self.speaker.speaking_until))
                sc = wk.score(fr) if (wk is not None and not quiet) else 0.0
            except Exception as e:
                sc = 0.0
                self.log(f"[voice] wake error: {e}")
            spk = self.speaker.is_speaking or time.time() < self.speaker.speaking_until
            med = self._media() if (not quiet or in_utt) else False      # the check spawns a process: only when there is sound
            thr = max(MIN_RMS, self._floor * 2.6)
            loud = rms > thr
            sustain = rms > thr * 0.6
            if not loud and not in_utt:
                self._floor = 0.97 * self._floor + 0.03 * rms
            if self.on_score:
                try:
                    self.on_score(sc, rms, spk or med)
                except Exception:
                    pass
            # unbroken sound for 10 s is music/TV even when pmset says nothing
            if loud:
                loud_run += 1
                gap = 0
            else:
                gap += 1
                if gap > 3:
                    loud_run = 0
            if loud_run >= LOUD_RUN_FRAMES:
                self._acoustic_until = self._clock + ACOUSTIC_BUSY_SECONDS
            # barge-in: kill speech the moment the wake model fires, before any transcript exists
            hot_run = hot_run + 1 if (spk and sc >= BARGE_THRESHOLD) else 0
            if hot_run >= BARGE_FRAMES:
                hot_run = 0
                self.speaker.stop()
                spk = True                      # this utterance still counts as "while speaking"
            # natural cut-in: the user's voice over Jarvis, louder than his own echo, for a moment.
            # The echo level learns only from frames that are NOT a cut-in candidate (so the user's voice
            # never raises the bar it has to clear).
            # Off unless JARVIS_CUTIN=1: while he talks, his own voice comes back through the mic and counts as a cut-in.
            if CUT_IN and spk and not self._ptt_active and not utt_cut:
                voice_over = rms > max(thr, echo_ref * CUT_RATIO)
                if not voice_over:
                    echo_ref = (1 - ECHO_ALPHA) * echo_ref + ECHO_ALPHA * rms
                cut_run = cut_run + 1 if voice_over else 0
                if cut_run >= CUT_FRAMES:
                    cut_run = 0
                    self._cut_off()
                    self._set_listening()
                    self.log("[voice] cut-in: he spoke over Jarvis")
                    utt_barge = utt_cut = True
                    busy = speaking = True
                    utt_ptt = False
                    if not in_utt:                       # start the utterance from a little before this frame
                        pre = [f for f, _ in preroll][-4:]
                        cur = pre + [fr]
                        scores = [0.0] * len(cur)
                        preroll.clear()
                        in_utt, anchored = True, False
                        silence, speech_frames = 0, CUT_FRAMES
                        t_start = self._clock - len(cur) * FRAME_SECONDS
                        continue
            # --- barge-in probe while Jarvis is talking
            if spk and not self._ptt_active:
                probe.append(fr)
                probe_n += 1
                if probe_n >= PROBE_EVERY and (probe_n >= PROBE_EVERY_LIGHT or not light.on()) and len(probe) >= PROBE_MIN and not self._probe_busy \
                        and self._barge is None:
                    probe_n = 0
                    # Only when the window really has sound in it: on near-silence Whisper invents
                    # words (measured: "What time is it?" from an rms-95 window).
                    win = np.concatenate(list(probe)[-12:]).astype(np.float32)
                    if float(np.sqrt(np.mean(win ** 2))) >= max(MIN_RMS * 1.5, self._floor * 2.6):
                        self._probe_busy = True
                        self._uq.put(("probe", list(probe), self._clock))
            elif probe:
                probe.clear()
                probe_n = 0
            hit = self._barge
            if hit is not None:                 # wake word heard over Jarvis's own voice
                self._barge = None
                pframes, pclock = hit
                since = max(0, int(round((self._clock - pclock) / FRAME_SECONDS)))
                tail = cur[-since:] if (in_utt and since) else []
                cur = list(pframes) + tail      # restart the utterance at the probe window
                scores = [0.0] * len(cur)
                in_utt, anchored, utt_barge = True, True, True
                silence = 0
                speech_frames = MIN_SPEECH_FRAMES
                busy = speaking = True
                utt_ptt = False
                t_start = self._clock - len(cur) * FRAME_SECONDS
                probe.clear()
                probe_n = 0
            if not in_utt:
                preroll.append((fr, sc))
                if loud or self._ptt_active:
                    in_utt, anchored = True, False
                    cur = [f for f, _ in preroll]
                    scores = [s for _, s in preroll]
                    silence = 0
                    speech_frames = 1 if loud else 0
                    busy, speaking = spk or med, spk
                    utt_ptt = self._ptt_active
                    released = 0
                    t_start = self._clock - len(cur) * FRAME_SECONDS
                    preroll.clear()
                self._tell_speaking(hearing=False)
                continue
            cur.append(fr)
            scores.append(sc)
            speech_frames += 1 if loud else 0
            busy = busy or spk or med
            speaking = speaking or spk
            utt_ptt = utt_ptt or self._ptt_active
            silence = 0 if (sustain or self._ptt_down) else silence + 1
            released = released + 1 if (utt_ptt and not self._ptt_down) else 0
            # Continuous noise (music / Jarvis's own voice): when the wake model fires deep inside the
            # utterance, keep only the last ~1.1 s so the wake word is at its start for the transcript.
            if (spk or med) and not utt_ptt and not anchored and len(cur) > FIRST_WINDOW \
                    and sc >= BARGE_THRESHOLD:
                cur, scores = cur[-14:], scores[-14:]
                anchored = True
            # Speech aimed at Jarvis (wake word at its start, push-to-talk, or a follow-up) may pause
            # mid-sentence like people do; anything else is cut short as before.
            fu = self._followup_t > 0 and 0 <= t_start - self._followup_t <= FOLLOWUP_SECONDS + ACK_EXTRA
            named = max(scores[:FIRST_WINDOW] or [0.0]) >= PREFILTER
            addressed = utt_ptt or (not utt_barge and not speaking and (fu or named))
            # The same for a reminder that wants to speak: is this him, talking to Jarvis?
            his = utt_ptt or utt_barge or (not busy and (fu or named or (
                self._convo_end > 0 and t_start - self._convo_end <= CONVO_SECONDS and conversation_on())))
            self._tell_speaking(hearing=his)
            if addressed:
                need = SILENCE_FRAMES_LONG if len(cur) >= LONG_UTT_FRAMES else SILENCE_FRAMES
                most = MAX_FRAMES
            else:
                need, most = SILENCE_FRAMES_QUICK, MAX_FRAMES_QUICK
            if utt_ptt and self._ptt_down and len(cur) >= most:
                # Held for half a minute, or the release never came (the page went away with the button down): the
                # microphone must not stay open for ever. What was said is handed over; to go on he presses again.
                self.log("[voice] push-to-talk ended after 30 seconds")
                self.hub.activity_threadsafe("Hold to talk ended after 30 seconds. Press again to say more.")
                self._ptt_down = False
            # After the release the command ends at once, however loud the room is: he let go.
            if silence >= need or len(cur) >= most or released >= PTT_TAIL:
                if speech_frames >= MIN_SPEECH_FRAMES:
                    self._tell_speaking(judged=1 if his else 0)
                    self._uq.put(Utterance(cur, scores, utt_ptt, busy, speaking, t_start, self._clock,
                                           utt_barge, utt_cut, his))
                self._tell_speaking(hearing=False)
                in_utt, cur, scores = False, [], []
                utt_barge = utt_cut = False
                if utt_ptt and not self._ptt_down:
                    self._ptt_active = False
        if in_utt and speech_frames >= MIN_SPEECH_FRAMES:
            self._uq.put(Utterance(cur, scores, utt_ptt, busy, speaking, t_start, self._clock, utt_barge, utt_cut))

    # ------------------------------------------------------------ STT worker (the decision)
    def _stt_worker(self) -> None:
        try:
            self.stt.warm_up()
        except Exception as e:
            self.log(f"[voice] whisper warm-up failed: {e}")
        while not self._stop.is_set():
            u = self._uq.get()
            if u is None:
                if self._stop.is_set() or self.frame_source is not None:
                    break
                continue
            try:
                if isinstance(u, tuple):
                    self._probe(u[1], u[2])
                else:
                    self._handle(u)
            except Exception as e:
                self.log(f"[voice] utterance error: {e!r}")
            finally:
                self._idle_if_listening()
                if getattr(u, "his", False):
                    self._tell_speaking(judged=-1)
        self.done.set()

    def _is_own_echo(self, text: str, u) -> bool:
        """True when this speech is Jarvis's own reply coming back through the speakers. Only checked for
        speech heard while Jarvis talks, or in the couple of seconds after (so a real request made later,
        even with the same words, is still answered), and only when most of the words are his."""
        said_at, said = self._said_words
        if not said or time.time() - said_at > 60:
            return False
        talking = u.speaking or self.speaker.is_speaking or time.time() < self.speaker.speaking_until + 2.0
        if not talking:
            return False
        mine = set(_words(text))
        if len(mine) < 2:                  # one word ("yes", "time") is too little to call it an echo
            return False
        return bool(mine) and len(mine & said) / len(mine) >= 0.6

    def _own_words(self, text: str) -> bool:
        """The mic heard Jarvis's own line coming back out of the speakers (the mic sound / echo while it talks).
        Such a transcript is never a cut-in, even if Whisper wrote the name in it."""
        try:
            last = next((t for t in reversed(self.hub.transcript) if t.get("role") == "jarvis"), None)
        except Exception:
            last = None
        if not last:
            return False
        mine, said = set(_words(text)), set(_words(str(last.get("text", ""))))
        return bool(mine) and len(mine & said) / len(mine) >= 0.6

    def _probe(self, frames: list, clock: float) -> None:
        """Jarvis is talking. Did the user say the wake word over it? Jarvis never says its own
        name, so the word in the mic audio means the user wants to cut in: stop speech NOW."""
        try:
            if not (self.speaker.is_speaking or time.time() < self.speaker.speaking_until):
                return
            text = self.stt.transcribe_fast(np.concatenate(frames))
            if DEBUG:
                self.log(f"[voice] probe: {text!r}")
            if text and (self._own_words(text) or probe_is_echo(text, self._said_words[1])):
                if DEBUG:
                    self.log(f"[voice] probe ignored, Jarvis's own voice: {text!r}")
                return
            if text and wake_anywhere(text)[0]:
                self._cut_off()                         # also cancels the reply still being written
                self._barge = (frames, clock)
                self._set_listening()
                self.log(f"[voice] barge-in: heard {text!r} over speech - stopped talking")
                self._decide("barge", text)
        finally:
            self._probe_busy = False

    def _handle(self, u: Utterance) -> None:
        self.stats["utterances"] += 1
        first_peak = max(u.scores[:FIRST_WINDOW] or [0.0])
        if self._wake_failed:
            first_peak = 1.0                    # no wake model: rely on the transcript alone
        followup = (self._followup_t > 0 and ((not u.busy and not u.speaking) or self._followup_any)
                    and 0 <= u.t_start - self._followup_t <= FOLLOWUP_SECONDS + (ACK_EXTRA if self._ack else 0))
        if followup:
            self._followup_any = False
        # No wake-model pre-filter: measured live (speaker -> Mac mic) the wake model scored real wake
        # phrases at only 0.009-0.03, so it filtered out genuine commands. Whisper costs ~0.15 s per
        # utterance, so every utterance is transcribed and the transcript is the gate.
        convo = (self._convo_end > 0 and conversation_on() and not u.ptt and not u.busy and not u.speaking
                 and -CONVO_COOLDOWN <= u.t_start - self._convo_end <= CONVO_SECONDS)
        if u.ptt or followup or convo:
            self._set_listening()
        audio = np.concatenate(u.frames)
        t0 = time.time()
        # Gate: only speech that starts with the wake word (or push-to-talk, a follow-up, or a live
        # conversation) gets the full transcription. Background noise and Jarvis's own voice stop here,
        # so they no longer keep the GPU busy.
        quick = None
        if not (u.ptt or followup or convo or self.dictating or u.cut):
            quick = self.stt.transcribe_fast(audio)
            # The quick model on Intel knows only English. When it says "another language" and the wake model heard
            # something like the name, the full transcription decides (it must still contain the name).
            other = getattr(self.stt, "foreign", False) and max(u.scores[:FIRST_WINDOW] or [0.0]) >= PREFILTER_BUSY
            if not other and (not quick or not strip_wake(quick)[0] and not wake_anywhere(quick)[0]):
                self.stats["transcribed"] += 1
                self.log(f"[voice] quick check: {quick!r} (no wake word, not transcribed in full)")
                self._decide("ignored-nowakeword", quick)
                return
        # Speed: a clear command the quick model already heard is used straight away; only unclear speech
        # goes to the large model (which takes several times longer).
        if quick and not u.busy and self.stt.fast_lp >= self.stt.FAST_SURE:
            from .stt import fix_words
            text = fix_words(quick)                 # the same 'cloud' -> 'Claude' fixes the large model gets
            self.stt.last_lp, self.stt.last_lang = self.stt.fast_lp, "en-fast"
        else:
            text = self.stt.transcribe(audio)
        self.stats["transcribed"] += 1
        self.log(f"[voice] heard: {text!r} (wake peak {first_peak:.3f}, whisper {time.time() - t0:.2f}s"
                 f"{', busy' if u.busy else ''}{', speaking' if u.speaking else ''})")
        if not text:
            self._decide("empty")
            return
        if not u.ptt and self._is_own_echo(text, u):
            self._decide("ignored-own-echo", text)           # the mic caught Jarvis's own reply: not a command
            return
        _has, _rest = strip_wake(text)                     # "Jarvis, start typing" -> "start typing"
        phrase = " ".join(_words(_rest if _has else text))
        # Typing mode: "start typing" / "stop typing". While it is on, what he says is typed into the app in
        # front, phrase by phrase (after each short pause), instead of being sent to Jarvis.
        if phrase in DICTATE_ON:
            self.dictating = True
            self._decide("dictate-on", text)
            self._say_line("Typing mode on, sir. Speak, and I will type it.")
            return
        if phrase in DICTATE_OFF:
            self.dictating = False
            self._decide("dictate-off", text)
            self._say_line("Typing mode off, sir.")
            return
        if self.dictating and not wake_anywhere(text)[0] and not u.ptt:
            if u.speaking:                               # Jarvis's own voice must not end up in his document
                self._decide("ignored-own-voice", text)
                return
            self._type_phrase(text)
            return
        # Playback-aware: while media plays or Jarvis speaks, only the exact word counts
        # (no measured mis-hearings), so lyrics have a higher bar to clear.
        if u.barge or (u.speaking and not u.ptt):   # own voice may come first: take what follows the wake word
            has_wake, rest = wake_anywhere(text)
        else:
            has_wake, rest = strip_wake(text, strict=u.busy and not u.ptt)
        if u.cut and not has_wake and not u.ptt:
            # He cut in on Jarvis mid-sentence: whatever he said is for Jarvis, correction or new idea alike.
            if is_stop(text):
                self.hub.interrupt_threadsafe()     # the cut-in already stopped it; this marks it as his Stop
                self._decide("cut-stop", text)
                return
            self._decide("cut-in", text)
            self._act(text, via="cut")
            return
        if u.ptt:
            self._followup_t = 0.0
            self._act(rest if has_wake else text, via="ptt")
            return
        if has_wake:
            self._followup_t = 0.0
            if u.speaking or self.speaker.is_speaking or time.time() < self.speaker.speaking_until + ECHO_TAIL:
                # He is talking and you said his name: stop him at once and listen, like a person would.
                self._cut_off()
                self._decide("wake-interrupt", text)
            if not rest.strip(" .,!?"):
                self._followup_t = u.t_end
                self._followup_any = u.barge    # after a barge-in the next words are the command
                self._tick()
                self._set_listening()
                self._answer_call()
                self._decide("wake-only")
                return
            if u.barge or u.speaking:
                # Spoken over Jarvis's own voice, the middle can come out garbled ("Go everywhere.
                # Stop." was measured for "Jarvis, stop"). If it ENDS in a stop phrase, it is a stop.
                tail = re.split(r"[.!?,;]", rest.strip(" .!?,;"))[-1]
                if is_stop(tail):
                    rest = tail
            self._act(rest, via="wake")
            return
        # A follow-up (the words right after a bare wake word) is exempt: the ack echo check below handles his own
        # "Yes, sir?", and the user's command often arrives inside the ack's speech plus the tail.
        if not has_wake and not u.ptt and not u.cut and not followup and heard_while_he_spoke(
                bool(u.speaking), self.speaker.is_speaking, self.speaker.speaking_until, time.time()):
            self._decide("ignored-own-voice", text)          # root fix for him talking to himself
            return
        if convo and not followup and hasattr(self.stt, "doubt"):
            self.stt.doubt(audio, text)
        if convo and not followup and self._convo_hears(text):
            return
        if followup:
            if (self._ack and _words(text) == _words(self._ack)) or is_ack_echo(text):   # its own "Yes, sir?" came back in
                self._decide("ignored-own-voice", text)
                return
            self._followup_t = 0.0
            self._act(text, via="followup")
            return
        self._decide("ignored-nowakeword", text)

    def _type_phrase(self, text: str) -> None:
        from ..tools import apps
        loop = self.hub.loop
        if loop is None:
            return
        import asyncio as _a
        fut = _a.run_coroutine_threadsafe(apps.dictate_text(text), loop)
        try:
            fut.result(timeout=8)
            self._decide("dictated", text)
        except Exception as e:  # noqa: BLE001
            fut.cancel()                    # do not let it paste later, after we said it failed
            self.log(f"[voice] could not type: {e}")
            self._decide("dictate-failed", str(e)[:80])
            self._say_line("I could not type that, sir.")

    def _say_line(self, text: str) -> None:
        self._said_words = (time.time(), set(_words(text)))      # it is not in the transcript: known as his own here
        try:
            self.speaker.speak(text)
        except Exception:
            pass

    def _convo_hears(self, text: str) -> bool:
        """He is mid-conversation and spoke without the name. Take it as a request, unless it is only
        Jarvis's own words coming back through the mic, a doubtful transcript, or him ending the chat.
        Returns True when it was handled (acted on or deliberately ignored)."""
        words = text.split()
        if END_CONVO.search(text) and len(words) <= 6:
            self._convo_end = 0.0
            self._decide("convo-end", text)
            return True
        if getattr(self.stt, "last_lp", 0.0) < CONVO_MIN_LP:
            self._decide("ignored-unsure", text)
            return True
        if is_ack_echo(text):                                # "Go ahead, sir.": his own acknowledgement, not a request
            self._decide("ignored-own-voice", text)
            return True
        from jarvis.core import answer_of
        if len(words) < 2 and _norm_word(text) not in CONVO_ONE_WORD and answer_of(text) is None and not is_stop(text):
            self._decide("ignored-short", text)
            return True
        try:                                                 # Jarvis's own last line, heard back
            last = next((t for t in reversed(self.hub.transcript) if t.get("role") == "jarvis"), None)
        except Exception:
            last = None
        if last:
            mine, said = set(_words(text)), set(_words(str(last.get("text", ""))))
            if mine and len(mine & said) / len(mine) >= 0.7:
                self._decide("ignored-own-voice", text)
                return True
        from .stt import _ECHO, _norm
        if _norm(text) in _ECHO:                             # Whisper reading its own hint back
            self._decide("ignored-unsure", text)
            return True
        self._convo_end = 0.0                                # re-opened when this turn is answered
        self._act(text, via="convo")
        return True

    def _act(self, text: str, via: str) -> None:
        text = drop_trailing_wake(text)
        text = text.strip()
        hub = self.hub
        on = convo_switch(text)
        if on is not None:
            from .. import settings
            settings.put("conversation", "on" if on else "off")
            self._convo_end = 0.0
            self._decide("convo-setting", text)
            try:
                self.speaker.speak("Conversation mode on, sir. You can carry on without my name." if on else
                                   "Conversation mode off, sir. Say my name each time.")
            except Exception:
                pass
            return
        if via in ("voice", "wake", "followup", "convo", "ptt", "cut"):
            self._convo_turn = True
            self._convo_turn_t = self._clock
        if hub.has_pending_permission and hub.loop:
            from jarvis.core import answer_of
            said = answer_of(text)
            if said is True:
                hub.loop.call_soon_threadsafe(hub.resolve_permission, None, True)
                self._decide("permission-yes", text)
                return
            if said is False:
                hub.loop.call_soon_threadsafe(hub.resolve_permission, None, False)
                self._decide("permission-no", text)
                from jarvis.core import stops_too
                if stops_too(text):                     # "stop it": stop what is running too, as typing it does
                    self.speaker.stop()
                    hub.interrupt_threadsafe(announce=False)     # (the answer was the reply: no "Stopped")
                return
        if is_stop(text) and self._answers_a_job(text):
            self._convo_turn = False                    # a stop ends the talk, as below
            self.speaker.stop()                         # "cancel" to a job's question: a no to the job, and a stop
            self.stats["submitted"] += 1
            self._decide("job-answer", text)
            hub.submit_threadsafe(text, "voice")
            return
        if is_stop(text):
            self._convo_turn = False                    # a stop ends the talk: do not open the mic again for more
            self.speaker.stop()
            hub.interrupt_threadsafe()
            self._decide("interrupt", text)
            return
        self.stats["submitted"] += 1
        self._decide("submit", text)
        from jarvis import timing
        timing.heard()                                  # only what is acted on: background talk must not start the clock
        hub.submit_threadsafe(text, "hotkey" if via == "ptt" else "voice")

    @staticmethod
    def _answers_a_job(text: str) -> bool:
        """ "cancel" or "never mind" right after a background job asked: the brain refuses the job's step with it.
        ("stop", "stop it" stay a plain stop.)"""
        from jarvis.core import answer_of, answer_word
        c = answer_word(text)
        if answer_of(text) is not False or not c or c.split()[0] in ("stop", "ఆపు"):
            return False
        from jarvis import brain
        return brain._job_just_asked(reply_pending=True)

    def _answer_call(self) -> None:
        """He said only "Jarvis". Answer aloud, so he knows he was heard and can go on. A greeting
        the first time in a while, a short "Yes, sir?" after that. His next words are the request."""
        self._ack = ""
        if not config.WAKE_REPLY:
            return
        now = time.time()
        if now - self._ack_at > GREET_AFTER:
            h = time.localtime().tm_hour
            line = greeting_for(h)
        else:
            line = ACKS[self._ack_n % len(ACKS)]
            self._ack_n += 1
        self._ack_at = now
        try:
            self.speaker.speak(line)
            self._ack = line
        except Exception:
            pass

    def _tick(self) -> None:
        if not self.chime:
            return
        try:
            subprocess.Popen(["afplay", "-v", "0.3", "/System/Library/Sounds/Tink.aiff"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass
