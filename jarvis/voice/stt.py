"""Local speech-to-text with mlx-whisper (offline once the model is cached)."""
from __future__ import annotations

import threading
import time

import numpy as np

from .. import config

# Bias Whisper towards the wake word. Measured: without it the Indian-English test voice came back as
# "Jara Mvis" / "Jarim Vase" / "Hijaravas"; with it every clip was transcribed "Jarvis" correctly, and
# ordinary sentences (no wake word) were not changed.
PROMPT = "Jarvis, open Safari. Hey Jarvis, what time is it?"

# whisper hallucinates these on near-silence
JUNK = {"you", "thank you.", "thanks for watching!", "bye.", ".", "thank you"}


class STT:
    def __init__(self, model: str | None = None):
        self.model = model or config.WHISPER_MODEL
        self._lock = threading.Lock()       # one transcription at a time (Metal)
        self.ready = False

    def warm_up(self) -> None:
        t = time.time()
        self.transcribe(np.zeros(16000, dtype=np.int16))
        self.ready = True
        print(f"[voice] whisper warm ({self.model}) in {time.time() - t:.1f}s")

    def transcribe(self, audio_i16: np.ndarray) -> str:
        import mlx_whisper
        a = audio_i16.astype(np.float32) / 32768.0
        with self._lock:
            r = mlx_whisper.transcribe(a, path_or_hf_repo=self.model, language="en",
                                       condition_on_previous_text=False, temperature=0.0,
                                       no_speech_threshold=0.6, verbose=None, fp16=True,
                                       initial_prompt=PROMPT)
        text = (r.get("text") or "").strip()
        if text.lower() in JUNK or text.strip() == PROMPT:   # silence -> echo of the prompt
            return ""
        return text
