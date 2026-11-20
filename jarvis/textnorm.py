"""Text cleaning that works for every script. A plain regex \\w drops the combining marks Telugu, Hindi and other
scripts use inside words, which cuts "అవును" into pieces; these helpers keep them."""
from __future__ import annotations

import re
import unicodedata


def _keep(c: str, extra: str = "") -> bool:
    return c.isalnum() or c in extra or c.isspace() or unicodedata.category(c)[0] == "M"


def clean(text: str, extra: str = "'") -> str:
    """Lower-case, punctuation to spaces (characters in `extra` are kept), spaces squeezed."""
    t = "".join(c if _keep(c, extra) else " " for c in (text or "").lower())
    return re.sub(r"\s+", " ", t).strip()


def words(text: str) -> list[str]:
    """Words of any script, lower-cased. Zero-width joiners inside words are kept out so spellings match."""
    return [w.replace("‌", "").replace("‍", "") for w in clean(text, "").split()]


_ENGLISH_WORDS = {"the", "is", "are", "what", "whats", "how", "me", "my", "in", "on", "to", "of", "and", "a", "an", "for", "with",
                  "tell", "do", "you", "it", "this", "that", "can", "could", "please", "show", "give", "any", "about", "when",
                  "where", "who", "why", "i", "we", "will", "would", "should", "have", "has", "was", "be", "not", "at", "from"}


def reply_language_note(text: str) -> str:
    """One line for the model about the language to answer in, decided from the letters he typed or said. A city or a topic
    (Hyderabad, Warangal) must not change it. Empty when it is unclear (romanised Telugu or Hindi, a single word)."""
    t = text or ""
    if any("ఀ" <= c <= "౿" for c in t):
        return "\nHis latest message is in Telugu script: answer in everyday spoken Telugu."
    if any("ऀ" <= c <= "ॿ" for c in t):
        return "\nHis latest message is in Devanagari: answer in everyday spoken Hindi."
    if t.isascii():
        ws = [w.strip("'") for w in clean(t, "'").split()]
        if sum(1 for w in ws if w in _ENGLISH_WORDS) >= 1 and len(ws) >= 2:
            return "\nHis latest message is in English: answer in English, even if it mentions a Telugu or Indian place, name or topic."
    return ""
