"""Learned recipes: a multi-step job that worked is saved as a skill, so next time Jarvis already knows the way.

Also "guidance that fades": the first few times a recipe runs, Jarvis says each step; after that, a short
hint. Recipes are skill files in the same format as the built-in skills, kept in the data folder (never in the
app's own skills folder, which an update replaces); the skills list reads both.
"""
from __future__ import annotations

import json
import re

from jarvis import config

DIR = config.DATA_DIR / "recipes"
BUILT_IN = config.ROOT / "skills"          # the app's own skills: a recipe never takes one of their names
TELL_TIMES = 3                     # full explanation for the first runs, then a hint


def _slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40]
    return s or "recipe"


def real_steps(steps) -> list[str]:
    """The steps that say something: at least three letters or digits. A model once saved a recipe whose steps were just
    "[" and "]"; that must not become a skill."""
    return [s.strip() for s in (steps or []) if isinstance(s, str) and sum(c.isalnum() for c in s) >= 3]


STEPS_LINE = "Steps (do them in order; check the screen after each one):"   # in every recipe ever saved


def _is_recipe(md) -> bool:
    """A skill file Jarvis saved as a recipe, not a built-in skill or one he wrote himself. Newer recipes carry a
    'Name:' line; recipes from older versions had none, but always the steps line, and often saved actions."""
    try:
        lines = md.read_text(encoding="utf-8").splitlines()
    except OSError:
        return False
    except UnicodeDecodeError:
        return md.with_suffix(".calls.json").exists()        # damaged: a recipe if it has saved actions
    return (any(x.startswith("Name: ") for x in lines[:3]) or STEPS_LINE in lines
            or md.with_suffix(".calls.json").exists())


def _taken_by_skill(slug: str) -> bool:
    """A built-in skill has that name (a recipe left there by an older version does not count)."""
    md = BUILT_IN / f"{slug}.md"
    return md.exists() and not _is_recipe(md)


DAMAGED = "\0damaged"       # not any name a recipe can have


def _name_of(slug: str) -> str | None:
    """The full name a saved recipe was given, or None when there is no recipe under that slug."""
    try:
        head = (DIR / f"{slug}.md").read_text(encoding="utf-8").splitlines()[:3]
    except OSError:
        return None
    except UnicodeDecodeError:
        return DAMAGED                  # a file is there, damaged: the slug is taken, not reused
    return next((x[6:].strip() for x in head if x.startswith("Name: ")), "")


def _free_slug(name: str) -> str:
    """The slug for this name: the same recipe saved again keeps its slug; another recipe whose name only shares
    the first 40 letters gets -2, -3 ... instead of overwriting it."""
    base = _slug(name)
    if _taken_by_skill(base):                # "Research" must not shadow the built-in research skill
        base = base[:33] + "-recipe"
    want = " ".join(name.split())
    slug, n = base, 1
    while True:
        had = _name_of(slug)
        if had is None or had.lower() == want.lower() or (had == "" and slug == base):
            return slug                      # free, the same recipe, or an older one (no Name line) of this name
        n += 1
        slug = f"{base[:36]}-{n}"


def save(name: str, description: str, steps: list[str]) -> str:
    """Write a recipe. Returns its skill name. Raises ValueError when there is no real step to save."""
    steps = real_steps(steps)
    if not steps:
        raise ValueError("no real steps")
    slug = _free_slug(name)
    body = "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1))
    text = (f"# {slug}: {' '.join(description.split())}\n"
            f"Name: {' '.join(name.split())}\n\n"
            f"Steps (do them in order; check the screen after each one):\n{body}\n")
    DIR.mkdir(parents=True, exist_ok=True)
    try:
        before = (DIR / f"{slug}.md").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        before = None
    tmp = DIR / f"{slug}.md.tmp"
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(DIR / f"{slug}.md")
    if before is not None and before.split("\n\n", 1)[-1] != text.split("\n\n", 1)[-1]:
        (DIR / f"{slug}.count").unlink(missing_ok=True)   # new steps: say each one aloud again at first
    return slug


def move_old() -> int:
    """Recipes saved by older versions into the app's skills folder move to the data folder (once, at start).
    Only recipe files are moved (see _is_recipe), with their .calls.json and .count. Returns how many."""
    import shutil
    moved = 0
    if not BUILT_IN.exists():
        return 0
    for md in list(BUILT_IN.glob("*.md")):
        if not _is_recipe(md):
            continue                          # a built-in skill, or one he wrote himself
        DIR.mkdir(parents=True, exist_ok=True)
        for f in (md, md.with_suffix(".calls.json"), md.with_suffix(".count")):
            if not f.exists():
                continue
            dest = DIR / f.name
            if dest.exists() and dest.stat().st_mtime >= f.stat().st_mtime:
                f.unlink()                    # the data folder already has it, newer: the old copy must not stay
                continue                      # here, or the skills list (built-ins first) shows the stale one
            shutil.move(str(f), str(dest))
        moved += 1
    return moved


def save_calls(slug: str, calls: list) -> None:
    """The exact actions that did the job, so the recipe can be replayed without the model."""
    clean = [{"tool": str(t), "input": dict(i)} for t, i in calls if isinstance(i, dict)]
    path = DIR / f"{slug}.calls.json"
    if clean:
        DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(clean, ensure_ascii=False), encoding="utf-8")
    else:
        path.unlink(missing_ok=True)         # re-saved with no actions: never replay the old ones


def calls_for(slug: str) -> list | None:
    try:
        d = json.loads((DIR / f"{slug}.calls.json").read_text(encoding="utf-8"))
        if not isinstance(d, list):
            return None
        # A damaged file keeps only well-formed steps; with any step dropped, none are replayed (half a recipe
        # run blind is worse than letting the model follow the written steps).
        ok = [c for c in d if isinstance(c, dict) and isinstance(c.get("tool"), str) and c["tool"]
              and isinstance(c.get("input", {}), dict)]
        return ok if ok and len(ok) == len(d) else None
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
        except (OSError, UnicodeDecodeError):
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
    DIR.mkdir(parents=True, exist_ok=True)
    (DIR / f"{slug}.count").write_text(str(n))
    return n


def tell_fully(slug: str) -> bool:
    """True for the first runs: say each step aloud. After that, only the short hint."""
    return times_run(slug) < TELL_TIMES
