"""The colour of Jarvis: one accent for the dashboard, the notch and the core. Saved, and changed live."""
from __future__ import annotations

import re

from jarvis import settings

DEFAULT = "#57cfff"
PRESETS = {"Ice": "#57cfff", "Violet": "#a78bfa", "Mint": "#5eead4", "Lime": "#a3e635", "Rose": "#fb7185", "Gold": "#fbbf24"}
_NAMES = {k.lower(): v for k, v in PRESETS.items()}
_NAMES.update({"blue": "#57cfff", "cyan": "#57cfff", "purple": "#a78bfa", "green": "#5eead4", "red": "#fb7185",
               "pink": "#fb7185", "yellow": "#fbbf24", "orange": "#fb923c", "white": "#e6f0f7"})


def resolve(value: str) -> str | None:
    """A preset or colour name, or #rrggbb, as #rrggbb. None if it is neither."""
    v = (value or "").strip().lower()
    if v in _NAMES:
        return _NAMES[v]
    return v if re.fullmatch(r"#[0-9a-f]{6}", v) else None


def current() -> str:
    return resolve(settings.get("accent")) or DEFAULT


def set_accent(value: str) -> str | None:
    """Save and tell every open screen. Returns the #rrggbb used, or None if the colour was not understood."""
    hexv = resolve(value)
    if hexv is None:
        return None
    settings.put("accent", hexv)
    try:
        from jarvis.core import hub
        hub.emit_threadsafe("accent", hex=hexv)
    except Exception:  # noqa: BLE001
        pass
    return hexv
