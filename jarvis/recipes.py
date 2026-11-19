"""Learned recipes: a multi-step job that worked is saved as a skill, so next time Jarvis already knows the way.

Also "guidance that fades": the first few times a recipe runs, Jarvis says each step; after that, a short
hint. Recipes are plain skill files in ~/Jarvis/skills, the same format as the built-in skills.
"""
from __future__ import annotations

import re

from jarvis import config

DIR = config.ROOT / "skills"
TELL_TIMES = 3                     # full explanation for the first runs, then a hint


def _slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40]
    return s or "recipe"


def save(name: str, description: str, steps: list[str]) -> str:
    """Write a recipe. Returns its skill name."""
    slug = _slug(name)
    body = "\n".join(f"{i}. {s.strip()}" for i, s in enumerate(steps, 1) if s.strip())
    text = (f"# {slug}: {' '.join(description.split())}\n\n"
            f"Steps (do them in order; check the screen after each one):\n{body}\n")
    DIR.mkdir(exist_ok=True)
    tmp = DIR / f"{slug}.md.tmp"
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(DIR / f"{slug}.md")
    return slug


def times_run(slug: str) -> int:
    p = DIR / f"{slug}.count"
    try:
        return int(p.read_text())
    except Exception:
        return 0


def bump(slug: str) -> int:
    n = times_run(slug) + 1
    (DIR / f"{slug}.count").write_text(str(n))
    return n


def tell_fully(slug: str) -> bool:
    """True for the first runs: say each step aloud. After that, only the short hint."""
    return times_run(slug) < TELL_TIMES
