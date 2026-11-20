"""A live check with the real model: a few read-only questions in English and Telugu, with the time each takes.
Nothing is written to your data (settings and memory go to a scratch folder). Run: .venv/bin/python scripts/live_smoke.py"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SLOW = 8.0                  # seconds: a turn slower than this is reported as BAD
QUESTIONS = [
    "What time is it?",
    "good night",
    "what is coming up this week",
    "how long is this script: one two three four five six seven eight nine ten",
    "ఇప్పుడు టైమ్ ఎంత?",
    "how much battery do I have",
    "plan my day",
    "focus for 20 minutes",
    "బ్యాటరీ ఎంత ఉంది",
    "what's the weather like in Hyderabad",
]


def main() -> int:
    scratch = tempfile.mkdtemp(prefix="jarvis-smoke-")
    env = dict(os.environ, JARVIS_SETTINGS_FILE=f"{scratch}/s.json", JARVIS_MEMORY_FILE=f"{scratch}/m.json")
    bad = 0
    for q in QUESTIONS:
        t = time.time()
        r = subprocess.run([sys.executable, "-m", "jarvis.brain", q], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
        said = [ln[len("[speak] "):] for ln in r.stdout.splitlines() if ln.startswith("[speak] ")]
        took = time.time() - t
        failed = any("cannot reach the internet" in x or "went wrong" in x or "busy" in x for x in said)
        ok = bool(said) and r.returncode == 0 and not failed and took < SLOW
        bad += not ok
        print(f"{'ok ' if ok else 'BAD'} {took:4.1f}s  {q!r} -> {' '.join(said)[:110]!r}")
        if not ok:                                  # show what happened inside the slow or failed turn
            for ln in r.stdout.splitlines():
                if ln.startswith(("[activity]", "[error]")):
                    print("      ", ln[:140])
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
