"""Offline wake word scoring with openWakeWord (hey_jarvis) + transcript-side wake phrase matching."""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np

from .. import config

MODELS_DIR = config.ROOT / "models"
MODEL_NAME = "hey_jarvis"

# Wake words accepted at the START of a transcript. Mis-hearings are only added when measured.
WAKE_FORMS = ("jarvis",
              # how Whisper writes the name when it hears other languages
              "జార్విస్", "జార్విస", "జార్వీస్", "జర్విస్", "చార్విస్", "చెర్విస్", "జార్విస్\u200c", "జార్విస్‌", "जार्विस", "जारविस", "जार्विज़", "ஜார்விஸ்", "ಜಾರ್ವಿಸ್", "ജാർവിസ്",
              "জার্ভিস", "જાર્વિસ", "ਜਾਰਵਿਸ", "جارفيس", "جاروس", "جارویس", "джарвис", "ジャービス", "자비스",
              "贾维斯", "賈維斯", "τζάρβις", "ג'רוויס", "จาร์วิส", "yarvis", "jarvís", "žarvis", "dżarwis")
LEAD_IN = ("hey", "ok", "okay", "hi", "hello", "yo",
           "హే", "హేయ్", "ఓయ్", "ఏయ్", "హలో", "హాయ్", "ఓకే", "हे", "हेय", "ओके", "हेलो", "हैलो", "अरे", "ओए")
# Mis-hearings MEASURED from Whisper base.en on the Indian-English `say` voice (Rishi), even with the
# "Jarvis" initial prompt: "Jaramvis", "JARAMVIS", "Jara Mvis", "Jarim Vase", "Jara movies", "Hijaravas".
# Matched on the first word or the first two words joined. Nothing else is accepted.
EXTRA_FORMS: tuple = ("jaramvis", "jarimvase", "jaramovies", "hijaravas")

_WORD = re.compile(r"[a-z']+")


def find_model_path() -> Path | None:
    for p in MODELS_DIR.glob("hey_jarvis*.onnx"):
        return p
    return None


def ensure_models() -> Path:
    """Download the models once into ./models, so later runs are offline."""
    MODELS_DIR.mkdir(exist_ok=True)
    p = find_model_path()
    if p is None or not (MODELS_DIR / "melspectrogram.onnx").exists():
        from openwakeword import utils
        try:
            utils.download_models(model_names=["hey_jarvis_v0.1"], target_directory=str(MODELS_DIR))
        except TypeError:
            utils.download_models(model_names=["hey_jarvis_v0.1"])
    p = find_model_path()
    if p is None:
        raise RuntimeError("hey_jarvis model missing")
    return p


class WakeWord:
    def __init__(self, threshold: float = 0.5):
        from openwakeword.model import Model
        mp = ensure_models()
        kw = dict(wakeword_models=[str(mp)], inference_framework="onnx")
        for a, b in (("melspec_model_path", "melspectrogram.onnx"), ("embedding_model_path", "embedding_model.onnx")):
            if (MODELS_DIR / b).exists():
                kw[a] = str(MODELS_DIR / b)
        try:
            self.model = Model(**kw)
        except TypeError:
            kw.pop("melspec_model_path", None); kw.pop("embedding_model_path", None)
            self.model = Model(**kw)
        self.threshold = threshold
        self._key = next(iter(self.model.models.keys()))

    def set_threshold(self, x: float) -> None:
        self.threshold = float(x)

    def score(self, frame_int16_1280: np.ndarray) -> float:
        out = self.model.predict(frame_int16_1280)
        return float(out.get(self._key, 0.0))

    def reset(self) -> None:
        try:
            self.model.reset()
        except Exception:
            pass


# ------------------------------------------------------------------ transcript matching
_TOK = re.compile(r"[^\s,.!?;:\-\u2014\u3001\u3002\u0964\u061F\u060C\"()\[\]]+")


def strip_wake(text: str, strict: bool = False) -> tuple[bool, str]:
    """(starts_with_wake_word, remainder).

    The wake word must come first, optionally after hey/ok/hi. strict=True accepts only the exact word
    "jarvis" (no measured mis-hearings)."""
    toks = list(_TOK.finditer(text))
    words = [m.group(0).lower().replace("\u2019", "'") for m in toks]
    i = 1 if words and words[0] in LEAD_IN else 0
    if i < len(words):
        if words[i] in WAKE_FORMS:
            n = 1
        elif strict:
            n = 0
        elif words[i] in EXTRA_FORMS:
            n = 1
        elif i + 1 < len(words) and words[i] + words[i + 1] in EXTRA_FORMS:
            n = 2
        else:
            n = 0
        if n:
            rest = text[toks[i + n - 1].end():].lstrip(" ,.:;!?-\u2014").strip()
            return True, rest
    return False, text


def wake_anywhere(text: str) -> tuple[bool, str]:
    """(has_wake_word, text after its FIRST occurrence). Used only for audio captured while Jarvis
    itself was talking, where Jarvis's own words can come before the user's "Jarvis, ..."."""
    for m in _TOK.finditer(text):
        if m.group(0).lower() in WAKE_FORMS:
            return True, text[m.end():].lstrip(" ,.:;!?-\u2014").strip()
    return False, text


def drop_trailing_wake(text: str) -> str:
    """"Pause the song. Hey Jarvis." -> "Pause the song." A name tacked on the end is him calling
    for attention, not part of the request, and it confuses the model."""
    toks = list(_TOK.finditer(text))
    words = [m.group(0).lower() for m in toks]
    if len(words) >= 2 and words[-1] in WAKE_FORMS:
        cut = len(words) - 1
        if cut >= 2 and words[cut - 1] in LEAD_IN:
            cut -= 1
        return text[:toks[cut].start()].rstrip(" ,;:-\u2014") or text
    return text
