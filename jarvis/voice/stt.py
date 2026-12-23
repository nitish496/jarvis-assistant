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
# Telugu pass: ordinary spoken Telugu with English loan words as people say them, so the
# transcript comes out in everyday Telugu script and not in Tamil, Hindi or letters of English.
TE_PROMPT = "జార్విస్, ఈ రోజు నా మెయిల్స్ చెక్ చేయి. మ్యూజిక్ ప్లే చెయ్యి."
TE_MARGIN = 0.15                # Telugu must beat the English reading by this much (short English words come out as Telugu spellings)
TE_STAMPS = True                # Telugu decodes better with timestamps on (measured: 0.87 vs 0.82)
EARLY_CLOUD = 0.3               # English probability below this: the cloud request starts at once, in parallel with the local passes
CLOUD_BUDGET = 5.0              # seconds the cloud may take, counted from when its request started; then the local reading is used
EN_SURE = 0.75                  # language detector: this sure it is English -> one English pass only

import re as _re

# Whisper hears the name Claude as "cloud". Fixed only where "cloud" cannot be meant.
_CLAUDE = [(_re.compile(r"\bcloud(?=[ -]?(?:code|desktop|app|ai|\.ai|chat|session|sonnet|opus)\b)", _re.I), "Claude"),
           (_re.compile(r"\b(ask|tell|open|switch to|go to) cloud\b(?! (?:storage|drive|backup|sync|computing|"
                        r"infrastructure|services?|hosting|providers?|servers?))", _re.I), lambda m: f"{m.group(1)} Claude"),
           # "in cloud", "to cloud": the name only when nothing follows ("jobs in cloud computing" is the other one)
           (_re.compile(r"\b(in|to) cloud(?=\s*(?:[.,!?;:]|$))", _re.I), lambda m: f"{m.group(1)} Claude"),
           (_re.compile(r"\bcloud's\b", _re.I), "Claude's"),
           (_re.compile(r"\bchart(?= (?:called|named|titled|on Claude|in Claude)\b)", _re.I), "chat")]


def fix_words(text: str) -> str:
    for rx, rep in _CLAUDE:
        text = rx.sub(rep, text)
    return text


# whisper hallucinates these on near-silence
JUNK = {"you", "thank you.", "thanks for watching!", "bye.", ".", "thank you", "i'm sorry.", "!", "thanks.",
        "thank you.", "you.", "okay.", "ok."}
# Lines Whisper makes up on music, video and its own voice (it was trained on a lot of YouTube). Seen in
# Jarvis's own log, heard while nobody spoke: "I'm going to go to the next video."
_MADE_UP = _re.compile(r"^(?:\W*(?:i'?m going to go to the next (?:video|one)|thanks? for watching|please subscribe|"
                       r"see you (?:in the )?next (?:video|time)|subtitles? by [\w .]+|like and subscribe)\W*)+$", _re.I)
_LOOP = _re.compile(r"(.{2,40}?)\1{3,}", _re.S)           # the same stretch four times running
_NORM = _re.compile(r"[\W_]+")


def _norm(text: str) -> str:
    return _NORM.sub(" ", text.lower()).strip()


_ECHO = {_norm(x) for p_ in (PROMPT, TE_PROMPT) for x in _re.split(r"(?<=[.!?])\s+", p_)} - {""}


def clean(text: str) -> str:
    """Drop what Whisper makes up on noise: its own prompt read back, and stuck loops."""
    text = (text or "").strip()
    if not text or text.lower() in JUNK or _MADE_UP.search(text):
        return ""
    sents = [_norm(x) for x in _re.split(r"(?<=[.!?])\s+", text) if _norm(x)]
    if len(sents) >= 2 and all(x in _ECHO for x in sents):   # silence -> the prompt echoed back
        return ""
    m = _LOOP.search(text)
    if m:
        before = text[:m.start()].strip()
        if len(before.split()) >= 3:                         # real words, then the model got stuck: keep the words
            return before
        if len(m.group(0)) >= 0.5 * len(text):               # mostly a loop: made up from noise
            return ""
        text = _LOOP.sub(r"\1", text).strip()
    return text


def has_telugu(text: str) -> bool:
    return len(_re.findall(r"[\u0C00-\u0C7F]", text)) >= 2


def cloud_result(future, started: float, budget: float | None = None) -> str:
    """The cloud's words, waiting no longer than the budget counted from `started`; '' if it is late or failed,
    so the caller keeps the local reading."""
    budget = CLOUD_BUDGET if budget is None else budget
    try:
        return future.result(timeout=max(0.05, budget - (time.time() - started))) or ""
    except Exception as e:  # noqa: BLE001
        print(f"[voice] cloud ears gave up after {time.time() - started:.1f}s ({type(e).__name__}); using the local reading")
        return ""


def multi_ready() -> bool:
    """Is the many-languages model fully on this Mac? (A half-finished download does not count.)"""
    if config.STT_ENGINE == "cpu":
        from . import stt_cpu
        return stt_cpu.ready(stt_cpu.MULTI)
    try:
        import os

        from huggingface_hub import snapshot_download
        d = snapshot_download(config.WHISPER_MULTI, local_files_only=True)
        return any(os.path.exists(os.path.join(d, f)) and os.path.getsize(os.path.join(d, f)) > 5e8
                   for f in ("weights.safetensors", "weights.npz", "model.safetensors"))
    except Exception:
        return False


def fetch_multi() -> None:
    if config.STT_ENGINE == "cpu":
        from . import stt_cpu
        return stt_cpu.fetch(stt_cpu.MULTI)
    from huggingface_hub import snapshot_download
    snapshot_download(config.WHISPER_MULTI)


IDLE_UNLOAD_SECONDS = 20 * 60          # release the speech models after 20 minutes without speech


class STT:
    def __init__(self, model: str | None = None):
        self.model = model or config.WHISPER_MODEL
        self._lock = threading.Lock()       # one transcription at a time (Metal)
        self.ready = False
        self._big = None if not model else False   # is the big model on disk? (checked on first use)
        self.mode = "en"                    # "en" or "multi" (set by the voice controller)
        self._models: dict = {}             # repo -> loaded model; mlx_whisper itself keeps only one
        self._last_use = time.time()        # when a model was last used (idle release)

    def _use_model(self, repo: str):
        """Load `repo` once per thread and keep it. mlx_whisper's own cache holds a single model, so before
        every call point it at the right one instead of letting it reload the weights from disk on each switch.
        (MLX streams belong to the thread that loaded the weights, so the cache is per thread.)"""
        import importlib

        import mlx.core as mx
        holder = importlib.import_module("mlx_whisper.transcribe").ModelHolder
        key = (threading.get_ident(), repo)
        self._last_use = time.time()
        m = self._models.get(key)
        if m is None:
            load = importlib.import_module("mlx_whisper.transcribe").load_model
            m = load(repo, dtype=mx.float16)
            self._models[key] = m
        holder.model, holder.model_path = m, repo
        return m

    def unload_idle(self, idle_seconds: float = IDLE_UNLOAD_SECONDS, now: float | None = None) -> bool:
        """Give the speech models' memory back after a long quiet time. The next speech loads them again (about 8 s).
        Returns True if anything was released."""
        now = now or time.time()
        import gc
        with self._lock:                          # checked under the lock: speech that just finished counts
            if not self._models or now - self._last_use < idle_seconds:
                return False
            self._models.clear()
            try:
                import importlib
                importlib.import_module("mlx_whisper.transcribe").ModelHolder.model = None
                import mlx.core as mx
                mx.clear_cache()
            except Exception:  # noqa: BLE001
                pass
            gc.collect()
        print("[voice] speech models released after a long quiet time")
        return True

    def start_idle_watch(self) -> None:
        """A background check every minute: release the models after IDLE_UNLOAD_SECONDS of quiet."""
        def watch():
            while True:
                time.sleep(60)
                try:
                    self.unload_idle()
                    from . import kokoro
                    kokoro.unload_idle()
                except Exception as e:  # noqa: BLE001
                    print(f"[voice] idle release failed: {e!r}")
        threading.Thread(target=watch, daemon=True, name="stt-idle-release").start()

    def warm_up(self) -> None:
        t = time.time()
        self.transcribe(np.zeros(16000, dtype=np.int16))
        try:
            with self._lock:
                self._use_model(config.WHISPER_MODEL)       # the quick model too, not only the big one
        except Exception as e:  # noqa: BLE001
            print(f"[voice] quick model warm failed: {e!r}")
        self.ready = True
        self.start_idle_watch()
        print(f"[voice] whisper warm ({self.model}) in {time.time() - t:.1f}s")

    def transcribe_fast(self, audio_i16: np.ndarray) -> str:
        """A quick English pass with the small model, used only to decide whether to bother with the big
        one. Costs a fraction of the GPU time, so background noise does not keep the Mac busy."""
        a = audio_i16.astype(np.float32) / 32768.0
        with self._lock:
            import mlx_whisper
            self._use_model(config.WHISPER_MODEL)
            r = mlx_whisper.transcribe(a, path_or_hf_repo=config.WHISPER_MODEL, language="en",
                                       condition_on_previous_text=False, temperature=0.0, no_speech_threshold=0.6,
                                       verbose=None, fp16=True, initial_prompt=PROMPT)
        text = (r.get("text") or "").strip()
        segs = r.get("segments") or []
        self.fast_lp = float(np.mean([x.get("avg_logprob", -9.0) for x in segs])) if segs else -9.0
        return "" if text.lower() in JUNK else text

    fast_lp = -9.0
    FAST_SURE = -0.5            # the quick model's average confidence above which its words are used as they are

    last_lp = 0.0                  # Whisper's average log-probability of the last clip (closer to 0 = surer)
    last_lang = "en"

    def _run(self, a, repo: str, language, prompt: str):
        import mlx_whisper
        self._use_model(repo)
        r = mlx_whisper.transcribe(a, path_or_hf_repo=repo, language=language, condition_on_previous_text=False,
                                   temperature=(0.0, 0.2, 0.4), compression_ratio_threshold=2.4,
                                   no_speech_threshold=0.6, verbose=None, fp16=True, initial_prompt=prompt)
        segs = r.get("segments") or []
        lp = float(np.mean([x.get("avg_logprob", -9.0) for x in segs])) if segs else -9.0
        return (r.get("text") or "").strip(), lp

    def _encode(self, a, repo: str):
        """The audio through Whisper's encoder ONCE; detection and every decode reuse the result."""
        import mlx.core as mx
        from mlx_whisper import audio
        model = self._use_model(repo)
        mel = audio.log_mel_spectrogram(a, n_mels=model.dims.n_mels, padding=audio.N_SAMPLES)
        seg = audio.pad_or_trim(mel, audio.N_FRAMES, axis=-2).astype(mx.float16)
        return model, model.encoder(seg[None])

    def _decode(self, model, feats, language: str, prompt: str, stamps: bool = False):
        """(text, avg_logprob) with Whisper's usual safety nets: a warmer retry when the result is a
        loop or very unsure, and silence when it thinks nobody spoke."""
        from mlx_whisper.decoding import DecodingOptions, decode
        r = None
        for temp in (0.0, 0.2, 0.4):
            r = decode(model, feats, DecodingOptions(language=language, prompt=prompt or None, temperature=temp,
                                                     without_timestamps=not stamps, fp16=True))
            r = r[0] if isinstance(r, list) else r
            if r.compression_ratio <= 2.4 and r.avg_logprob >= -1.0:
                break
        if r.no_speech_prob > 0.6 and r.avg_logprob < -1.0:
            return "", r.avg_logprob
        return (r.text or "").strip(), float(r.avg_logprob)

    def _p_english(self, model, feats) -> float:
        """How sure Whisper's language detector is that this is English (it cannot tell Telugu from
        Tamil or Hindi, but it is reliable that clear English IS English)."""
        from mlx_whisper import decoding
        _, probs = decoding.detect_language(model, feats)
        p = probs if isinstance(probs, dict) else probs[0]
        self.last_probs = dict(p)
        return float(p.get("en", 0.0))

    last_probs: dict = {}
    # Languages Whisper reads well on its own once it knows which one it is. The Indian languages are left out
    # on purpose: they go to Gemini, which hears them far better.
    LOCAL_LANGS = {"es", "fr", "de", "it", "pt", "nl", "pl", "ru", "ja", "ko", "zh", "tr", "id", "vi", "sv", "uk", "cs", "ro", "el", "ar", "he", "th"}
    LANG_SURE = 0.6

    def sure_foreign(self) -> str:
        """A language code when the detector is sure of one Whisper can read by itself, else ''."""
        if not self.last_probs:
            return ""
        lang, p = max(self.last_probs.items(), key=lambda kv: kv[1])
        return lang if p >= self.LANG_SURE and lang in self.LOCAL_LANGS else ""

    def transcribe(self, audio_i16: np.ndarray) -> str:
        a = audio_i16.astype(np.float32) / 32768.0
        with self._lock:
            # "multi" used to hand the clip to the big model with the language left open. Measured: English took
            # twice as long (0.63 s against 0.33 s) and Telugu came back in Latin letters ("E, Rooju, Vata
            # Varanam"). The path below does everything it did, so both modes now use it.
            if self._big is None:
                self._big = multi_ready()
            if not self._big:                           # only the small English model is here
                text, self.last_lp = self._run(a, self.model, "en", PROMPT)
                self.last_lang = "en"
                return fix_words(clean(text))
            # English and Telugu: clear English gets one English pass; anything else is tried in
            # both languages and the one Whisper is surer about (and is not a loop) is kept.
            repo = config.WHISPER_MULTI
            if len(a) > 30 * 16000:                     # longer than one Whisper window: the slow, general way
                en, lp_en = self._run(a, repo, "en", PROMPT)
                self.last_lp, self.last_lang = lp_en, "en"
                return fix_words(clean(en))
            model, feats = self._encode(a, repo)
            try:
                p_en = self._p_english(model, feats)
            except Exception as e:  # noqa: BLE001
                print(f"[voice] language check failed: {e!r}")
                p_en = 1.0
            if p_en < EN_SURE and (lang := self.sure_foreign()):          # French, Spanish, Japanese ...: in its own language
                txt, lp = self._decode(model, feats, lang, "")
                if txt:
                    self.last_lp, self.last_lang = lp, lang
                    return clean(txt)
            early, t_cloud = None, 0.0
            if p_en < EARLY_CLOUD:                      # clearly not English: ask Gemini now, while the local passes run
                from . import geminiears as _g
                if _g.enabled() and _g.MIN_S <= len(a) / 16000 <= _g.MAX_S:
                    from concurrent.futures import ThreadPoolExecutor
                    _ex = ThreadPoolExecutor(1)
                    early, t_cloud = _ex.submit(_g.transcribe, audio_i16), time.time()
                    _ex.shutdown(wait=False)
            en, lp_en = self._decode(model, feats, "en", PROMPT)
            self.last_lp, self.last_lang = lp_en, "en"
            if p_en >= EN_SURE:
                return fix_words(clean(en))
            if config.WHISPER_TE and config.WHISPER_TE != repo:  # a bigger model just for Telugu
                tm, tf = self._encode(a, config.WHISPER_TE)
                te, lp_te = self._decode(tm, tf, "te", TE_PROMPT, stamps=TE_STAMPS)
            else:
                te, lp_te = self._decode(model, feats, "te", TE_PROMPT, stamps=TE_STAMPS)
            te = clean(te)
            if te and has_telugu(te) and lp_te >= lp_en + TE_MARGIN:
                self.last_lp, self.last_lang = lp_te, "te"
                best_lp, best = lp_te, te
            else:
                best_lp, best = lp_en, fix_words(clean(en))
            from . import geminiears                    # not clear English and Whisper unsure: Gemini listens too
            if geminiears.wanted(p_en, best_lp, len(a), telugu=has_telugu(best) or geminiears.foreign_script(best)):
                if early is None:
                    from concurrent.futures import ThreadPoolExecutor
                    _ex2 = ThreadPoolExecutor(1)
                    early, t_cloud = _ex2.submit(geminiears.transcribe, audio_i16), time.time()
                    _ex2.shutdown(wait=False)
                heard = cloud_result(early, t_cloud)
                if heard:
                    self.last_lp, self.last_lang = max(best_lp, -0.3), "te-cloud" if has_telugu(heard) else "cloud"
                    return clean(heard) if geminiears.foreign_script(heard) else fix_words(clean(heard))
            return best


def make() -> STT:
    """The speech recognition that suits this Mac's chip."""
    if config.STT_ENGINE == "cpu":
        from .stt_cpu import CpuSTT
        return CpuSTT()
    return STT()
