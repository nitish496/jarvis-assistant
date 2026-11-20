"""Which voice Jarvis speaks with. The choice is saved, so it survives a restart.
Five Gemini voices (need the internet and the Gemini key), plus the steady local one."""
from __future__ import annotations

from jarvis import config, settings

GEMINI = ["Charon", "Puck", "Kore", "Fenrir", "Aoede"]
LOCAL = "Local"
FEEL = {"Charon": "deep and calm", "Puck": "light and quick", "Kore": "clear and firm",
        "Fenrir": "warm and bold", "Aoede": "bright and easy", LOCAL: "steady, works offline"}


def current() -> str:
    """The saved choice, else the Gemini voice from the environment if the engine is Gemini, else Local."""
    v = settings.get("voice")
    if v in GEMINI or v == LOCAL:
        return v
    return config.CHARON_VOICE if config.TTS_ENGINE == "charon" and config.CHARON_VOICE in GEMINI else LOCAL


def gemini_voice() -> str:
    """The name to hand to Gemini speech: the saved one if it is a Gemini voice, else the configured one."""
    v = settings.get("voice")
    return v if v in GEMINI else config.CHARON_VOICE


def engine() -> str:
    """'charon' (Gemini voice) or 'local', by the saved choice; falls back to the configured engine."""
    v = settings.get("voice")
    if v in GEMINI:
        return "charon"
    if v == LOCAL:
        return "kokoro" if config.TTS_ENGINE == "kokoro" else "say" if config.TTS_ENGINE == "say" else "kokoro"
    return config.TTS_ENGINE


on_change = None            # the app sets this, so a new pick swaps the live speaker


def pick(name: str) -> str | None:
    """Save a voice by name (any case). Returns the proper name, or None if there is no such voice."""
    n = (name or "").strip().lower()
    for v in GEMINI + [LOCAL]:
        if v.lower() == n:
            settings.put("voice", v)
            if on_change:
                try:
                    on_change()
                except Exception:  # noqa: BLE001
                    pass
            return v
    return None


def listing() -> list[dict]:
    cur = current()
    return [{"name": v, "feel": FEEL[v], "current": v == cur} for v in GEMINI + [LOCAL]]
