"""Skills: ready-made ways of working (study, research, ...) that Jarvis loads when a job calls
for one. Each skill is a text file in ~/Jarvis/skills: the first line is "# name: one-line
description", the rest is the method. Add your own by dropping in another .md file. Recipes Jarvis saved
for you (recipes.DIR, in the data folder) are listed too; a built-in skill keeps its name."""
from __future__ import annotations

from jarvis import config

DIR = config.ROOT / "skills"


def all_skills() -> dict[str, tuple[str, str]]:
    """name -> (description, full text)"""
    from jarvis import recipes
    out = {}
    files = sorted(DIR.glob("*.md")) + (sorted(recipes.DIR.glob("*.md")) if recipes.DIR != DIR else [])
    for f in files:
        if f.stem in out:
            continue
        try:
            text = f.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue                    # a damaged file must not hide every other skill
        first = text.splitlines()[0] if text else ""
        desc = first.lstrip("# ").split(":", 1)[-1].strip() if ":" in first else first.lstrip("# ").strip()
        out[f.stem] = (desc, text)
    return out


def menu() -> str:
    return "\n".join(f"- {n}: {d}" for n, (d, _) in all_skills().items())
