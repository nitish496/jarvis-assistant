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
