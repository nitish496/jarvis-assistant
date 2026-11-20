"""'What can you do?': a short answer about this Mac's own setup, not a feature dump."""
from __future__ import annotations

from jarvis import reminders
from jarvis.core import hub
from jarvis.tools.registry import Tool, register

GROUPS = ("Music", "Files", "Apps", "Web", "Mail", "Personal", "Screen", "System", "Tasks")


async def _about(**_) -> str:
    on = [g for g in GROUPS if hub.capabilities.get(g, True)]
    off = [g for g in GROUPS if not hub.capabilities.get(g, True)]
    left = sum(1 for x in reminders._load() if not x.get("done"))
    parts = [f"Ready for: {', '.join(on) or 'nothing'}."]
    if off:
        parts.append(f"Switched off: {', '.join(off)}.")
    parts.append(f"{left} reminder{'s' if left != 1 else ''} waiting.")
    try:
        from jarvis import autopilot, voices
        parts.append(f"Voice: {voices.current()}." + (" Focus mode is on." if autopilot.focusing() else ""))
    except Exception:  # noqa: BLE001
        pass
    parts.append("Also: any language including Telugu, voice and colour changes, focus mode, good night, "
                 "a weekly recap, exam reminders, and local thinking when the internet drops.")
    return " ".join(parts)


register(Tool("what_can_you_do", "Say briefly what Jarvis can do right now on this Mac: which areas are on, and how many reminders wait.",
              {"type": "object", "properties": {}}, "System", 1, _about,
              summary=lambda i: "Checked what I can do"))


async def _forget_approvals(**_) -> str:
    from jarvis import approvals
    approvals.forget()
    return "Done, sir. I will ask before anything risky again."


register(Tool("forget_approvals", "Forget every 'always yes' approval, so Jarvis asks again for risky actions.",
              {"type": "object", "properties": {}}, "System", 1, _forget_approvals,
              summary=lambda i: "Cleared my remembered approvals"))


async def _set_voice(name: str = "", **_) -> str:
    from jarvis import voices
    if not name.strip():
        cur = voices.current()
        return f"I am using {cur}. Others: " + ", ".join(f"{v['name']} ({v['feel']})" for v in voices.listing() if not v["current"]) + "."
    v = voices.pick(name)
    if v is None:
        return "I do not have that voice. Try Charon, Puck, Kore, Fenrir, Aoede or Local."
    return f"Switched to {v}, sir."


register(Tool("set_voice", "Change Jarvis's speaking voice. Names: Charon, Puck, Kore, Fenrir, Aoede (Gemini, online), or Local (steady, offline). With no name, say which voice is in use.",
              {"type": "object", "properties": {"name": {"type": "string"}}}, "System", 2, _set_voice,
              summary=lambda i: f"Switched voice to {i.get('name', '')}".strip()))


async def _set_colour(colour: str = "", **_) -> str:
    from jarvis import theme
    got = theme.set_accent(colour)
    if got is None:
        return "I do not know that colour. Try ice, violet, mint, lime, rose or gold, or a hex like #ff8800."
    return f"Done, sir. Jarvis is {colour.strip().lower()} now."


register(Tool("set_colour", "Change Jarvis's accent colour on the dashboard and the notch. Colour: ice, violet, mint, lime, rose, gold, blue, purple, green, red, pink, yellow, orange, white, or a hex like #ff8800.",
              {"type": "object", "properties": {"colour": {"type": "string"}}, "required": ["colour"]}, "System", 1, _set_colour,
              summary=lambda i: f"Changed colour to {i.get('colour', '')}"))


async def week_recap() -> str:
    from jarvis import habits
    return habits.week_recap()


register(Tool("week_recap", "Tell him what Jarvis did for him in the last seven days (counts of the things he used most).",
              {"type": "object", "properties": {}}, "System", 0, week_recap,
              summary=lambda i: "Looking at this week"))
