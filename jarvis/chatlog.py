"""Every conversation kept on this Mac, one file a day, so old chats can be searched later.

Only what was said is kept (his words and Jarvis's replies), in ~/Library/Application Support/Jarvis/chats.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import time
from pathlib import Path

from jarvis import config

DIR = config.DATA_DIR / "chats"   # the same folder as every other store (a scratch one in tests)
KEEP_DAYS = 365


def _file(day: str | None = None) -> Path:
    return DIR / f"{day or dt.date.today().isoformat()}.jsonl"


def record(role: str, text: str, source: str = "") -> None:
    """Add one finished line. Never raises: losing a line must not break the conversation."""
    try:
        text = " ".join(str(text).split())
        if not text:
            return
        DIR.mkdir(parents=True, exist_ok=True)
        with _file().open("a", encoding="utf-8") as f:
            f.write(json.dumps({"t": time.time(), "role": role, "text": text[:2000], "source": source}, ensure_ascii=False) + "\n")
    except Exception as e:  # noqa: BLE001
        print(f"[chatlog] {e!r}")


def search(words: str, days: int = 60, limit: int = 12) -> list[dict]:
    """Lines from the last `days` days that contain every word asked for, newest first."""
    want = [w for w in re.findall(r"[\w']+", words.lower()) if len(w) > 1]
    if not want or not DIR.exists():
        return []
    cutoff = dt.date.today() - dt.timedelta(days=days)
    out = []
    for f in sorted(DIR.glob("*.jsonl"), reverse=True):
        try:
            day = dt.date.fromisoformat(f.stem)
        except ValueError:
            continue
        if day < cutoff:
            continue
        for line in reversed(f.read_text(encoding="utf-8").splitlines()):
            try:
                d = json.loads(line)
            except Exception:
                continue
            low = d.get("text", "").lower()
            if all(w in low for w in want):
                out.append({**d, "day": f.stem})
                if len(out) >= limit:
                    return out
    return out


def prune() -> int:
    """Delete day files older than KEEP_DAYS. Returns how many were removed."""
    if not DIR.exists():
        return 0
    cutoff = dt.date.today() - dt.timedelta(days=KEEP_DAYS)
    gone = 0
    for f in DIR.glob("*.jsonl"):
        try:
            if dt.date.fromisoformat(f.stem) < cutoff:
                f.unlink()
                gone += 1
        except ValueError:
            continue
    return gone
