"""Learned routines (the idea behind Atticus's "learns"): a request that worked once runs again without the model.

When a voice or typed request is answered with safe tool calls that all succeeded, the calls are saved under the
request's words. The next time the same words come, the saved calls run directly through the normal gate: no model
call, so it is fast and cannot change its mind. Rules that keep it safe:
- a step that needs approval (asks first) is never saved and never replayed;
- requests that depend on context ("this", "that", "it", "the tab") are never saved;
- at most 200 routines; "forget how to <words>" removes one.
"""
from __future__ import annotations

import asyncio
import json
import re
import threading
import time

from jarvis import config, store

FILE = config.DATA_DIR / "learned.json"
MAX = 200
_lock = threading.Lock()
CONTEXT = re.compile(r"\b(this|that|it|them|those|these|the tab|the window|the other|last|previous|again|another)\b")
# A step whose input holds a date the model worked out ("remind me to call mom tomorrow" -> due 2026-12-16 09:00)
# is right only on the day it was learned: replayed a week later it would set the reminder in the past.
DATED = re.compile(r"\b\d{4}-\d{1,2}-\d{1,2}\b|\b\d{1,2}/\d{1,2}/\d{2,4}\b")


def _key(text: str) -> str:
    from jarvis import textnorm
    t = textnorm.clean(text, "'").replace("'", "").strip()
    t = re.sub(r"^(?:please |can you |could you |hey jarvis |jarvis )+", "", t)
    t = re.sub(r"(?: please| for me| now)+$", "", t)
    return re.sub(r"\s+", " ", t).strip(" .?!")


def _load() -> dict:
    return store.load_json(FILE, dict, "learned routines")


def _save(d: dict) -> None:
    config.save_text(FILE, json.dumps(d, ensure_ascii=False, indent=1))


def safe_to_learn(text: str, steps: list) -> bool:
    """Only plain, repeatable requests with safe, successful steps."""
    from jarvis.tools import registry
    key = _key(text)
    if not steps or len(key.split()) > 8 or len(key) < 4 or CONTEXT.search(key):
        return False
    for name, inp, ok in steps:
        if not ok or name not in registry.REGISTRY or name in ("ask_claude_app", "run_steps", "delegate"):
            return False
        tool = registry.REGISTRY[name]
        if name in registry.ALWAYS_ASK or tool.must_ask(inp):
            return False
        if DATED.search(json.dumps(inp, ensure_ascii=False, default=str)):
            return False
    return True


def learn(text: str, steps: list) -> bool:
    if not safe_to_learn(text, steps):
        return False
    with _lock:
        d = _load()
        new = _key(text)
        d[new] = {"steps": [[n, i] for n, i, _ in steps], "learned": time.time(), "used": 0}
        if len(d) > MAX:
            # The new one has not been used yet either, but it is not the one to go.
            for k in sorted((k for k in d if k != new), key=lambda k: d[k].get("used", 0))[: len(d) - MAX]:
                d.pop(k, None)
        _save(d)
    return True


def lookup(text: str):
    """The saved steps for these words, or None."""
    with _lock:
        d = _load()
    hit = d.get(_key(text))
    return hit["steps"] if hit else None


class Partial(str):
    """replay()'s answer when some steps ran and then one failed (a str, so callers can say it as it is).
    forgotten: the routine was dropped (False: kept, the step was only held back by the repeat guard)."""
    forgotten = True


async def replay(text: str):
    """Run the saved steps through the gate. Returns the reply text, or None if there is nothing to replay."""
    steps = lookup(text)
    if not steps:
        return None
    from jarvis.core import hub
    from jarvis.tools import registry
    for name, inp in steps:                          # every step first: a refused late step must not leave early ones run
        tool = registry.REGISTRY.get(name)
        if (tool is None or not hub.capabilities.get(tool.group, True)   # switched off for now: keep the routine
                or name in registry.ALWAYS_ASK or await asyncio.to_thread(tool.must_ask, inp)   # (may ask macOS)
                or DATED.search(json.dumps(inp, ensure_ascii=False, default=str))):
            return None                              # changed since it was learned, or dated: let the model handle it
    outs = []
    for name, inp in steps:
        ok, out = await registry.execute(name, inp)
        if not ok:
            if not outs:
                return None                          # nothing ran yet: the model can do the whole request
            # Some steps already ran: handing the request to the model would run them again. Say what happened,
            # and forget the routine, so next time the model does the request instead of failing the same way.
            from jarvis.tools.registry import REPEAT_REFUSAL
            forget = not (out or "").startswith(REPEAT_REFUSAL)  # the repeat guard is no fault of the routine: keep it
            if forget:
                with _lock:
                    d = _load()
                    if d.pop(_key(text), None) is not None:
                        _save(d)
            why = out.strip().rstrip(".")[:120] if out else ""
            res = Partial(" ".join(outs)[:300] + f" But this step did not work: {name.replace('_', ' ')}"
                          + (f" ({why})" if why else "") + ".")
            res.forgotten = forget
            return res
        outs.append(out or "Done.")
    with _lock:
        d = _load()
        k = _key(text)
        if k in d:
            d[k]["used"] = d[k].get("used", 0) + 1
            _save(d)
    return " ".join(o for o in outs if o)[:400] or "Done."


def forget(text: str) -> bool:
    m = re.fullmatch(r"(?:please )?(?:forget|unlearn) (?:how to )?(.+)", _key(text))
    if not m:
        return False
    with _lock:
        d = _load()
        k = _key(m.group(1))
        if k not in d:
            return False
        d.pop(k)
        _save(d)
    return True


def all_routines() -> dict:
    with _lock:
        return _load()
