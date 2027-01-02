"""Telugu (and other) speech that the local model cannot follow: the clip goes to Gemini as audio and comes back as text.
Only clips that are not clearly English and that Whisper is unsure about are sent, and never when the setting is off.
The clip is not kept anywhere on this Mac."""
from __future__ import annotations

import io
import time
import wave

import numpy as np

from jarvis import config, settings
from jarvis.core import hub

PROMPT = ("Transcribe this short voice clip exactly as spoken. The speaker may use any language: Telugu, Hindi, "
          "Tamil, Spanish, French, Japanese, English, or a mix of two. Write each language in its own script "
          "(Telugu in Telugu letters, Hindi in Devanagari, and so on). Output only the words spoken: no "
          "translation, no notes, no quotes. If there is no clear speech, output nothing.")
MIN_S, MAX_S = 0.5, 25.0            # shorter is noise; longer goes the slow local way
used = 0                            # how many clips went to Gemini (shown in diagnostics)
last_error = ""


def enabled() -> bool:
    """On by default; 'off' in settings, or the local model, stops every upload. Needs a Gemini key."""
    return hub.provider != "local" and settings.get("cloud_ears", "on") != "off" and bool(config.keys("gemini"))


def foreign_script(text: str) -> bool:
    """Words in a non-Latin script (Telugu, Hindi, Arabic, Japanese ...): Whisper's confidence there is not to be trusted."""
    return sum(1 for c in text if ord(c) > 0x2FF and c not in "\u2018\u2019\u201c\u201d\u2013\u2014\u2026\u20b9") >= 2


def wanted(p_english: float, best_lp: float, n_samples: int, telugu: bool = False,
           en_sure: float = 0.75, unsure: float = -0.45, not_english: float = 0.3) -> bool:
    """Send this clip? Either Whisper read it in a non-Latin script (its confidence there is not to be trusted:
    measured confident and wrong), or English is very unlikely and Whisper is unsure of its reading. Overlapping
    speech (someone talking over Jarvis) lowers the English score a little: that must NOT go to the cloud."""
    secs = n_samples / 16000
    if not (enabled() and MIN_S <= secs <= MAX_S):
        return False
    return (telugu and p_english < en_sure) or (p_english < not_english and best_lp < unsure)


def wav_bytes(audio_i16: np.ndarray) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
        w.writeframes(np.asarray(audio_i16, dtype=np.int16).tobytes())
    return buf.getvalue()


def _tidy(text: str) -> str:
    t = (text or "").strip().strip('"').strip("'").strip()
    low = t.lower()
    if low in ("", "nothing", "none", "no speech", "[silence]") or low.startswith(("i cannot", "i can't", "sorry")):
        return ""
    return " ".join(t.split())


_clients: dict = {}


def _client(key: str):
    """One connection kept per key: a fresh one for every clip costs a second or more."""
    if key not in _clients:
        from google import genai
        from google.genai import types
        _clients[key] = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=10000))
    return _clients[key]


def _ask(audio_i16: np.ndarray, key: str, model: str | None = None) -> str:
    from google.genai import types
    r = _client(key).models.generate_content(
        model=model or config.GEMINI_MODEL,
        contents=[PROMPT, types.Part.from_bytes(data=wav_bytes(audio_i16), mime_type="audio/wav")],
        config=types.GenerateContentConfig(temperature=0.0, max_output_tokens=300))
    return r.text or ""


ask = _ask                          # tests swap this


STAGGER = 2.0                       # seconds with no answer before the next attempt is raced alongside (measured: normal 1.6 s, a stall 10 s or more)


def transcribe(audio_i16: np.ndarray) -> str:
    """The words in the clip, or '' if Gemini could not be reached or heard nothing. Attempts (a key and a model each,
    at most three) start one after another: the next starts at once if one fails, or after STAGGER seconds if one is
    still running, and the first to answer wins. So a stalled request costs about two seconds, not ten."""
    from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
    global used, last_error
    models = [config.GEMINI_MODEL] + [m for m in config.GEMINI_BACKUPS if m != config.GEMINI_MODEL][:1]
    plan = [(key, model) for key in config.keys("gemini") for model in models][:3]
    if not plan or hub.provider == "local":
        return ""

    def job(key: str, model: str) -> tuple[str, float]:
        t0 = time.time()
        text = _tidy(ask(audio_i16, key) if model == models[0] else ask(audio_i16, key, model))
        return text, time.time() - t0

    ex = ThreadPoolExecutor(max_workers=len(plan))
    pending, launched = set(), 0
    try:
        while True:
            if launched < len(plan) and not pending:
                pending.add(ex.submit(job, *plan[launched])); launched += 1
            done, pending = wait(pending, timeout=STAGGER if launched < len(plan) else None, return_when=FIRST_COMPLETED)
            for f in done:
                try:
                    text, took = f.result()
                except Exception as e:  # noqa: BLE001
                    last_error = type(e).__name__
                    continue
                used += 1
                last_error = ""
                print(f"[voice] cloud ears: {len(audio_i16) / 16000:.1f}s clip -> {text!r} in {took:.1f}s")
                return text
            if not done and launched < len(plan):               # still waiting: race the next attempt alongside
                pending.add(ex.submit(job, *plan[launched])); launched += 1
            elif not pending and launched >= len(plan):
                return ""
    finally:
        ex.shutdown(wait=False, cancel_futures=True)
