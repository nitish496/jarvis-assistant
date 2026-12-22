"""Matching the name he said with the name of a chat or a sender, by whole words. Every tool that sends to a person
uses these, so a message for Ann never goes to Joanna or to "Ann's class"."""
from __future__ import annotations

import asyncio
import contextlib
import unicodedata

_JOINERS = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u200e\u200f\ufe0e\ufe0f"))


def words(text: str) -> list[str]:
    """The words of a name in lower case, without emoji and punctuation. Vowel signs (Telugu, Hindi) stay in the word."""
    t = unicodedata.normalize("NFKC", str(text or "")).casefold().translate(_JOINERS)
    return "".join(c if unicodedata.category(c)[0] in "LNM" else " " for c in t).split()


def same(a: str, b: str) -> bool:
    """The same name, give or take capitals, spaces, punctuation and emoji."""
    wa = words(a)
    return wa == words(b) if wa else bool(a.strip()) and a.strip() == b.strip()


def within(want: str, name: str) -> bool:
    """Every word of want, in order and whole, somewhere in name: "ravi" in "Ravi Kumar", never "ann" in "Joanna"."""
    w, n = words(want), words(name)
    if not w:
        return bool(want.strip()) and want.strip() in name
    return any(n[i:i + len(w)] == w for i in range(len(n) - len(w) + 1))


def short(text: str, limit: int = 80) -> str:
    """The start of a text for a one-line question. A cut is marked, so a long message never looks complete."""
    t = " ".join(str(text or "").split())
    return t if len(t) <= limit else f"{t[:limit]}… ({len(t) - limit} more characters)"


@contextlib.contextmanager
def no_way_back(task: "asyncio.Future"):
    """Around the wait for a step that cannot be taken back (the press or the script that sends). A Stop ends the wait,
    not the step, so the CancelledError carries the step as .sending: whoever keeps a "sent" mark waits for that."""
    from jarvis.core import keep
    keep(task)
    task.add_done_callback(lambda t: t.cancelled() or t.exception())     # looked at: no "never retrieved" noise
    try:
        yield
    except asyncio.CancelledError as e:
        e.sending = task
        raise
