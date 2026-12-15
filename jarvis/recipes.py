"""Learned recipes: a multi-step job that worked is saved as a skill, so next time Jarvis already knows the way.

Also "guidance that fades": the first few times a recipe runs, Jarvis says each step; after that, a short
hint. Recipes are plain skill files in ~/Jarvis/skills, the same format as the built-in skills.
"""
from __future__ import annotations

import json
import re

from jarvis import config

DIR = config.ROOT / "skills"
TELL_TIMES = 3                     # full explanation for the first runs, then a hint


def _slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40]
    return s or "recipe"


def real_steps(steps) -> list[str]:
    """The steps that say something: at least three letters or digits. A model once saved a recipe whose steps were just
    "[" and "]"; that must not become a skill."""
    return [s.strip() for s in (steps or []) if isinstance(s, str) and sum(c.isalnum() for c in s) >= 3]


def _taken_by_skill(slug: str) -> bool:
    """A skill file of that name exists and is not a recipe (recipes carry a 'Name:' line and their own steps)."""
    try:
        head = (DIR / f"{slug}.md").read_text(encoding="utf-8").splitlines()[:3]
    except OSError:
        return False
    return not any(x.startswith("Name: ") for x in head)


def save(name: str, description: str, steps: list[str]) -> str:
    """Write a recipe. Returns its skill name. Raises ValueError when there is no real step to save."""
    steps = real_steps(steps)
    if not steps:
        raise ValueError("no real steps")
    slug = _slug(name)
    if _taken_by_skill(slug):                # "Research" must not overwrite the built-in research skill
        slug = (slug[:33] + "-recipe")
    body = "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1))
    text = (f"# {slug}: {' '.join(description.split())}\n"
            f"Name: {' '.join(name.split())}\n\n"
            f"Steps (do them in order; check the screen after each one):\n{body}\n")
    DIR.mkdir(exist_ok=True)
    tmp = DIR / f"{slug}.md.tmp"
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(DIR / f"{slug}.md")
    return slug


def save_calls(slug: str, calls: list) -> None:
    """The exact actions that did the job, so the recipe can be replayed without the model."""
    clean = [{"tool": str(t), "input": dict(i)} for t, i in calls if isinstance(i, dict)]
    path = DIR / f"{slug}.calls.json"
    if clean:
        DIR.mkdir(exist_ok=True)
        path.write_text(json.dumps(clean, ensure_ascii=False), encoding="utf-8")
    else:
        path.unlink(missing_ok=True)         # re-saved with no actions: never replay the old ones


def calls_for(slug: str) -> list | None:
    try:
        d = json.loads((DIR / f"{slug}.calls.json").read_text(encoding="utf-8"))
        return d if isinstance(d, list) and d else None
    except Exception:
        return None


def find_by_name(text: str) -> str | None:
    """The recipe whose name is exactly what he said (ignoring case, punctuation and 'please')."""
    def norm(x: str) -> str:
        x = re.sub(r"[^a-z0-9 ]+", " ", x.lower())
        return re.sub(r"\s+", " ", re.sub(r"\bplease\b", " ", x)).strip()
    want = norm(text)
    if not want or not DIR.exists():
        return None
    for f in DIR.glob("*.calls.json"):
        slug = f.name[:-len(".calls.json")]
        try:                                             # one damaged file must not break every request
            lines = (DIR / f"{slug}.md").read_text(encoding="utf-8").splitlines()
        except OSError:
            lines = []
        head = (lines or [""])[0]
        full = next((x[5:] for x in lines[:3] if x.startswith("Name: ")), "")   # the whole name; the slug is cut at 40
        if (norm(slug.replace("-", " ")) == want or (full and norm(full) == want)
                or (head.startswith("# ") and norm(head[2:].split(":")[0].replace("-", " ")) == want)):
            return slug
    return None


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
