"""Speech-to-text on the processor, for Macs without Apple Silicon (the MLX engine in stt.py needs that chip).

Whisper base.en, 8-bit, through sherpa-onnx. Measured on two processor cores with 24 spoken commands: "Jarvis" was
heard in 38 of 40 clips (half of them noisy), 0.45 s a clip. The small.en model took three times the work and heard 32.
A second model of the same size, fetched only when "all languages" is switched on, tells the language; what is not
English goes to Gemini when that is allowed, as on Apple Silicon.
"""
from __future__ import annotations

import gc
import hashlib
import os
import re
import tarfile
import threading
import time
import urllib.request
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np

from .. import config, light
from . import stt

URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-whisper-{}.tar.bz2"
DIR = Path(os.getenv("JARVIS_STT_DIR", str(Path(__file__).resolve().parents[2] / "models" / "whisper")))
# Each file is checked against the known SHA-256 before it is used.
FILES = {
    "base.en": {"encoder.int8.onnx": "ef6b936f4c9b1d90a3b68634b60c4ed8576b26172b33c2535ec0e933c9edb823",
                "decoder.int8.onnx": "f7162ad6db2dbef16cfaeaa7f945b9d7dd9c1b8d472f6aca82f2273d185e4d41",
                "tokens.txt": "306cd27f03c1a714eca7108e03d66b7dc042abe8c258b44c199a7ed9838dd930"},
    "base": {"encoder.int8.onnx": "0b8fb1304b6109976038efff5ace81720e00386f3ff6b54ee8c75291ca0a1e11",
             "decoder.int8.onnx": "9759d217388a01b3a4c7c15533201067b48ae819c4daafc8624e64b9409dc02d",
             "tokens.txt": "b34b360dbb493e781e479794586d661700670d65564001f23024971d1f2fa126"},
}
ENGLISH, MULTI = "base.en", "base"
_NOTE = re.compile(r"\([^)]*\)|\[[^\]]*(?:\]|$)")          # "(static)", "[Music]": a description, not words
MAX_S = 28.0                                              # Whisper reads at most 30 s at once
SAME = 0.6                                                # measured: clear clips 0.67 and more, wrong guesses 0.58 and less
_fetch_lock = threading.Lock()


def path(name: str, part: str) -> Path:
    return DIR / f"{name}-{part}"


def ready(name: str = ENGLISH) -> bool:
    return all(path(name, p).exists() for p in FILES[name])


def fetch(name: str = ENGLISH, url: str | None = None) -> None:
    """Download one model (about 200 MB; 160 MB is kept). A file only gets its real name once its checksum is right."""
    with _fetch_lock:
        if ready(name):
            return
        DIR.mkdir(parents=True, exist_ok=True)
        want = {f"{name}-{p}": (path(name, p), sha) for p, sha in FILES[name].items()}
        with urllib.request.urlopen(url or URL.format(name), timeout=60) as r, tarfile.open(fileobj=r, mode="r|bz2") as tar:
            for m in tar:
                hit = want.get(os.path.basename(m.name)) if m.isfile() else None
                if hit is None:
                    continue
                dest, sha = hit
                part, h = dest.with_name(dest.name + ".part"), hashlib.sha256()
                try:
                    with tar.extractfile(m) as src, open(part, "wb") as out:
                        while block := src.read(1 << 20):
                            h.update(block)
                            out.write(block)
                    if h.hexdigest() != sha:
                        raise RuntimeError(f"{dest.name} did not download correctly (checksum differs)")
                    part.replace(dest)
                finally:
                    part.unlink(missing_ok=True)
        if not ready(name):
            raise RuntimeError("the speech model download is incomplete")


def words(text: str) -> str:
    """What was said, without Whisper's notes about sounds."""
    text = " ".join(_NOTE.sub(" ", text or "").split())
    return spelled(text) if re.search(r"\w", text) else ""


# How this model spells the name. It takes no hint, as the one for Apple Silicon does. MEASURED with the Indian English
# Mac voice and with Hindi speech: Jaramvys, Jaramvass, Jarmvise, Jervis, Jharvess, Jharvish, Hejarves, Higarvis, Jovis.
_NAME = re.compile(r"\b(?:h[eiy]{1,2}[jg]|j)h?[aeiou]+r+[aeiou]*m?[aeiou]*[vw][aeiouy]+(?:s+|z|sh)e?\b|\bj[ao]v[ei]s\b", re.I)
# "Java, stop": only as the whole sentence, because people do talk about Java.
_STOP = re.compile(r"\W*(?:java|javi|jovi)\W+(stop\W*)", re.I)


def only_name(text: str) -> bool:
    """Nothing but the name, also when the model got stuck on it ("Jarvis Jarvis Jarvis ...", "Java Java Java")."""
    w = re.findall(r"\w+", text.lower())
    return bool(w) and (set(w) == {"jarvis"} or len(w) > 2 and set(w) <= {"jarvis", "java"})


def longer_than_a_name(a: np.ndarray) -> bool:
    """Is there more sound than the name alone takes? Measured: 0.4 to 0.7 s alone, 1.1 s and more with one short word."""
    loud = np.flatnonzero(np.abs(a) > 0.05 * np.abs(a).max())
    return len(loud) > 0 and loud[-1] - loud[0] > 0.9 * 16000


def spelled(text: str) -> str:
    """The text with the name spelt as the rest of Jarvis knows it."""
    if m := _STOP.fullmatch(text):
        return "Jarvis, " + m.group(1)
    return _NAME.sub("Jarvis", text)


class CpuSTT(stt.STT):
    """The same calls as STT. This engine gives no confidence, so fast_lp says only whether to look again."""

    def __init__(self):
        super().__init__(ENGLISH)
        self._big = None
        self.foreign = False            # did the quick pass hear a language that is not English?

    def _model(self, name: str):
        self._last_use = time.time()
        m = self._models.get(name)
        if m is None:
            import sherpa_onnx
            fetch(name)
            m = sherpa_onnx.OfflineRecognizer.from_whisper(
                encoder=str(path(name, "encoder.int8.onnx")), decoder=str(path(name, "decoder.int8.onnx")),
                tokens=str(path(name, "tokens.txt")), language="en" if name == ENGLISH else "", num_threads=light.threads())
            self._models[name] = m
        return m

    def _hear(self, audio_i16: np.ndarray, name: str, again: bool = False) -> tuple[str, str]:
        """(words, language) of a clip of any length."""
        a = audio_i16.astype(np.float32) / 32768.0
        model, step, out, lang = self._model(name), int(MAX_S * 16000), [], "en"
        for i in range(0, max(1, len(a)), step):
            s = model.create_stream()
            s.set_option("max_tokens_per_second", "20")       # the default of 6 cuts quick speech and Indian scripts short
            s.accept_waveform(16000, a[i:i + step])
            model.decode_stream(s)
            out.append(words(s.result.text))
            self.foreign = "foreign language" in s.result.text.lower()
            if i == 0 and name != ENGLISH:
                lang = s.result.lang or "en"
        self._last_use = time.time()
        text = " ".join(x for x in out if x)
        if name == ENGLISH and only_name(text):
            # "Jarvis, stop" often comes out as "Jarvis". Heard again with half a second of silence in front, the word is there.
            if not again and longer_than_a_name(a):
                more, _ = self._hear(np.concatenate([np.zeros(8000, np.int16), audio_i16]), name, again=True)
                if more.lower().startswith("jarvis") and not only_name(more):
                    return more, lang
            return "Jarvis", lang
        return text, lang

    def warm_up(self) -> None:
        t = time.time()
        with self._lock:
            self._hear(np.zeros(16000, dtype=np.int16), ENGLISH)
        self.ready = True
        self.start_idle_watch()
        print(f"[voice] speech recognition ready on the processor ({ENGLISH}) in {time.time() - t:.1f}s")

    def unload_idle(self, idle_seconds: float = stt.IDLE_UNLOAD_SECONDS, now: float | None = None) -> bool:
        now = now or time.time()
        with self._lock:
            if not self._models or now - self._last_use < idle_seconds:
                return False
            self._models.clear()
            gc.collect()
        print("[voice] speech models released after a long quiet time")
        return True

    def _many(self) -> bool:
        if self._big is None:
            self._big = ready(MULTI)
        return bool(self._big) and self.mode == "multi"

    def transcribe_fast(self, audio_i16: np.ndarray) -> str:
        with self._lock:
            text, _ = self._hear(audio_i16, ENGLISH)
            self.foreign = self.foreign and self._many()
        self.fast_lp = -9.0 if self._many() else 0.0         # English only: there is no better model to ask again
        return "" if text.lower() in stt.JUNK else text

    def doubt(self, audio_i16: np.ndarray, text: str) -> None:
        """Sets last_lp for a clip without the name in it. Whisper gives no confidence here, so the clip is heard again with
        some noise added: clear speech gives the same words, a guess at a distant television gives others."""
        if self.last_lang in ("cloud", "te-cloud") or not text:
            return
        a = audio_i16.astype(np.float32)
        noise = np.random.default_rng(0).normal(0, 0.3 * float(np.sqrt(np.mean(a ** 2))), len(a))
        with self._lock:
            again, _ = self._hear(np.clip(a + noise, -32768, 32767).astype(np.int16), ENGLISH if self.last_lang == "en" else MULTI)
        again = stt.clean(again) if self.last_lang != "en" else stt.fix_words(stt.clean(again))
        x, y = (re.findall(r"\w+", t.lower()) for t in (text, again))
        if len(x) < 3:                                       # one or two words: compare the letters
            x, y = "".join(x), "".join(y)
        self.last_lp = 0.0 if SequenceMatcher(None, x, y).ratio() >= SAME else -2.0

    def transcribe(self, audio_i16: np.ndarray) -> str:
        with self._lock:
            self.last_lp, self.last_lang = 0.0, "en"
            if self._many():
                text, lang = self._hear(audio_i16, MULTI)
                if lang in self.LOCAL_LANGS and text:        # read on this Mac, as the README promises
                    self.last_lang = lang
                    return stt.clean(text)
                if lang != "en" and text:
                    from . import geminiears
                    if geminiears.enabled() and geminiears.MIN_S <= len(audio_i16) / 16000 <= geminiears.MAX_S:
                        from concurrent.futures import ThreadPoolExecutor
                        ex = ThreadPoolExecutor(1)
                        got = stt.cloud_result(ex.submit(geminiears.transcribe, audio_i16), time.time())
                        ex.shutdown(wait=False)
                        if got:
                            self.last_lang = "te-cloud" if stt.has_telugu(got) else "cloud"
                            return stt.clean(got) if geminiears.foreign_script(got) else stt.fix_words(stt.clean(got))
            text, _ = self._hear(audio_i16, ENGLISH)
            return stt.fix_words(stt.clean(text))
