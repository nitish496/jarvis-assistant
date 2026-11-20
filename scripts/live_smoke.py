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
QUESTIONS = [
    "What time is it?",
    "good night",
    "what is coming up this week",
    "how long is this script: one two three four five six seven eight nine ten",
    "ఇప్పుడు టైమ్ ఎంత?",
]


def main() -> int:
    scratch = tempfile.mkdtemp(prefix="jarvis-smoke-")
    env = dict(os.environ, JARVIS_SETTINGS_FILE=f"{scratch}/s.json", JARVIS_MEMORY_FILE=f"{scratch}/m.json")
    bad = 0
    for q in QUESTIONS:
        t = time.time()
        r = subprocess.run([sys.executable, "-m", "jarvis.brain", q], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
        said = [ln[len("[speak] "):] for ln in r.stdout.splitlines() if ln.startswith("[speak] ")]
        ok = bool(said) and r.returncode == 0
        bad += not ok
        print(f"{'ok ' if ok else 'BAD'} {time.time() - t:4.1f}s  {q!r} -> {' '.join(said)[:110]!r}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
