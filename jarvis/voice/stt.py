"""Local speech-to-text with mlx-whisper (offline once the model is cached)."""
from __future__ import annotations

import threading
import time

import numpy as np

from .. import config

# Bias Whisper towards the wake word. Measured: without it the Indian-English test voice came back as
# "Jara Mvis" / "Jarim Vase" / "Hijaravas"; with it every clip was transcribed "Jarvis" correctly, and
# ordinary sentences (no wake word) were not changed.
PROMPT = "Jarvis, open Safari. Hey Jarvis, ask Claude in the Claude app. Open Claude Code."

# Whisper hears the name Claude as "cloud". Fixed only where "cloud" cannot be meant.
import re as _re
_CLAUDE = [(_re.compile(r"\bcloud(?=[ -]?(?:code|desktop|app|ai|\.ai|chat|session|sonnet|opus)\b)", _re.I), "Claude"),
           (_re.compile(r"\b(ask|tell|open|switch to|go to|in|to) cloud\b(?! (?:storage|drive|backup|sync))", _re.I),
            lambda m: f"{m.group(1)} Claude"),
           (_re.compile(r"\bcloud's\b", _re.I), "Claude's"),
           (_re.compile(r"\bchart(?= (?:called|named|titled|on Claude|in Claude)\b)", _re.I), "chat")]


def fix_words(text: str) -> str:
    for rx, rep in _CLAUDE:
        text = rx.sub(rep, text)
    return text

# whisper hallucinates these on near-silence
JUNK = {"you", "thank you.", "thanks for watching!", "bye.", ".", "thank you"}


def multi_ready() -> bool:
    """Is the many-languages model fully on this Mac? (A half-finished download does not count.)"""
    try:
        import os

        from huggingface_hub import snapshot_download
        d = snapshot_download(config.WHISPER_MULTI, local_files_only=True)
        return any(os.path.exists(os.path.join(d, f)) and os.path.getsize(os.path.join(d, f)) > 5e8
                   for f in ("weights.safetensors", "weights.npz", "model.safetensors"))
    except Exception:
        return False


def fetch_multi() -> None:
    from huggingface_hub import snapshot_download
    snapshot_download(config.WHISPER_MULTI)


class STT:
    def __init__(self, model: str | None = None):
        self.model = model or config.WHISPER_MODEL
        self._lock = threading.Lock()       # one transcription at a time (Metal)
        self.ready = False
        self._big = None if not model else False   # is the big model on disk? (checked on first use)
        self.mode = "en"                    # "en" or "multi" (set by the voice controller)

    def warm_up(self) -> None:
        t = time.time()
        self.transcribe(np.zeros(16000, dtype=np.int16))
        self.ready = True
        print(f"[voice] whisper warm ({self.model}) in {time.time() - t:.1f}s")

    def transcribe(self, audio_i16: np.ndarray) -> str:
        import mlx_whisper
        a = audio_i16.astype(np.float32) / 32768.0
        with self._lock:
            multi = self.mode == "multi"
            if self._big is None:
                self._big = multi_ready()
            # The big model hears accents far better than the small English one, so it is used for
            # English as well whenever it is on this Mac. "multi" also lets it pick the language.
            r = mlx_whisper.transcribe(a, path_or_hf_repo=config.WHISPER_MULTI if (multi or self._big) else self.model,
                                       language=None if multi else "en",
                                       condition_on_previous_text=False, temperature=0.0,
                                       no_speech_threshold=0.6, verbose=None, fp16=True,
                                       initial_prompt=PROMPT)
        text = (r.get("text") or "").strip()
        if text.lower() in JUNK or text.strip() == PROMPT:   # silence -> echo of the prompt
            return ""
        return fix_words(text)
