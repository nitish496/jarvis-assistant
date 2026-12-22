"""Local action log: one JSON line per tool call (allowed, denied or failed)."""
from __future__ import annotations

import json
import threading
import time

from jarvis import config

_lock = threading.Lock()
PREVIEW = 300
MAX_BYTES = 8 * 1024 * 1024      # keep the log bounded: past this, only the newest half is kept


def _rotate() -> None:
    """Called under the lock. Trim the oldest lines when the file is too big."""
    try:
        if config.ACTION_LOG.stat().st_size <= MAX_BYTES:
            return
        with open(config.ACTION_LOG, "rb") as f:
            f.seek(-MAX_BYTES // 2, 2)
            f.readline()                         # drop the partial first line
            tail = f.read()
        tmp = config.ACTION_LOG.with_name(config.ACTION_LOG.name + ".tmp")
        tmp.write_bytes(tail)
        tmp.replace(config.ACTION_LOG)
    except OSError:
        pass


def log(tool: str, input: dict, level: int, outcome: str, result: str = "") -> dict:
    """outcome: ok | denied | off | error | cancelled | unknown"""
    entry = {"ts": time.time(), "tool": tool, "input": _safe(input), "level": level,
             "outcome": outcome, "result": (result or "")[:PREVIEW]}
    from jarvis import jobs
    if jobs.current_job():                       # done by a background job, not at his request (see routines, habits)
        entry["job"] = jobs.current_job()
    try:
        with _lock:
            _rotate()
            with open(config.ACTION_LOG, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception as e:  # logging must never break an action
        print(f"[actionlog] could not write: {e!r}")
    return entry


def recent(n: int = 50) -> list[dict]:
    try:
        lines = config.ACTION_LOG.read_text(encoding="utf-8").splitlines()[-n:]
    except Exception:
        return []
    out = []
    for ln in lines:
        try:
            out.append(json.loads(ln))
        except Exception:
            pass
    return out


def _safe(obj):
    try:
        json.dumps(obj)
        return obj
    except Exception:
        return repr(obj)
