"""Stop or pause whatever is playing on the Mac, and check that it really went quiet.

Why this exists: the old 'stop' only stopped Jarvis's own speech, and 'stop the song' only looked at the
Music app. A song playing in Safari or Chrome, or in Spotify, was never touched, yet Jarvis said "Stopped".
Now: find what is playing (macOS keeps a list of media playback), press the Play/Pause media key, then
look again. Only a re-check that shows silence is reported as done.
"""
from __future__ import annotations

import asyncio
import re
import time

from jarvis.tools import registry
from jarvis.tools.registry import Tool, ToolError, register, schema

MEDIA_RE = re.compile(r"WebKit Media Playback|HTMLMediaElement|Media Playback|\"Playing audio\"", re.I)
BROWSERS = ("Safari", "Google Chrome")
PLAYERS = ("Music", "Spotify")          # these say themselves whether they play
PLAY_PAUSE_KEY = 16          # NX_KEYTYPE_PLAY on the Mac keyboard


def _sources(out: str) -> list[str]:
    """Who is playing sound, from the text of `pmset -g assertions`. Browsers say it themselves ("Playing audio",
    "WebKit Media Playback"); for other apps the sound system holds an "audio-out" entry in their name. The rules
    for reading it are voice/media.py's, which also leave out Jarvis's own voice."""
    from jarvis.voice import media
    blocks: list[tuple[int, str, str]] = []
    for line in out.splitlines():
        m = media._HEAD.match(line)
        if m:
            blocks.append((int(m.group(1)), m.group(2), line))
        elif blocks and line.startswith(("\t", "    ")):
            blocks[-1] = (*blocks[-1][:2], blocks[-1][2] + "\n" + line)
    found = set()
    for pid, owner, text in blocks:
        if MEDIA_RE.search(text):
            if not media._ignored(pid, owner):
                found.add(_app_name(owner, text))
        elif "audio-out" in text.lower() and "coreaudiod" in owner.lower():
            m = media._CREATED.search(text)
            who = media._proc_name(int(m.group(1))) if m else ""
            if not m or media._ignored(int(m.group(1)), who):
                continue
            name = _app_name(who.rsplit("/", 1)[-1])
            if name not in BROWSERS:             # they speak for themselves, and this entry outlives a paused video
                found.add(name)
    return sorted(found)


def _app_name(owner: str, text: str = "") -> str:
    low = f"{owner} {text}".lower()
    if "chrome" in low:
        return "Google Chrome"
    if "webkit" in low or "safari" in low:
        return "Safari"
    return next((p for p in PLAYERS if owner.lower() == p.lower()), owner or "an app")


async def playing_sources() -> list[str]:
    """Names of what holds media playback right now, from macOS's own power assertions."""
    code, out = await registry.zsh("pmset -g assertions", timeout=5)
    return await asyncio.to_thread(_sources, out) if code == 0 else []      # (it asks ps who a process is)


PAUSE_JS = "document.querySelectorAll('video,audio').forEach(function(m){m.pause()});'done'"


async def pause_all_browser_media(app: str) -> int:
    """Pause every video and audio element in every tab of a browser. Pausing something that is already
    paused does nothing, so no detection is needed. Returns how many tabs were asked."""
    # Safari: `do JavaScript "..." in tab`. Chrome and other Chromium browsers: `execute tab javascript "..."`.
    run_js = f'execute t javascript "{PAUSE_JS}"' if app != "Safari" else f'do JavaScript "{PAUSE_JS}" in t'
    script = (f'tell application "{app}"\n set n to 0\n repeat with w in windows\n  repeat with t in tabs of w\n'
              f'   try\n    {run_js}\n    set n to n + 1\n   end try\n'
              f'  end repeat\n end repeat\n return n\nend tell')
    code, out = await registry.osa(script, timeout=25)
    return int(out) if code == 0 and out.strip().isdigit() else 0


async def audio_playing() -> bool:
    return bool(await playing_sources())


def _press_play_pause() -> None:
    import Quartz
    for down in (True, False):
        flags = 0xA00 if down else 0xB00
        data1 = (PLAY_PAUSE_KEY << 16) | ((0xA if down else 0xB) << 8)
        ev = Quartz.NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
            14, (0, 0), flags, 0, 0, None, 8, data1, -1)
        Quartz.CGEventPost(0, ev.CGEvent())


async def _player_state(app: str) -> str:
    code, out = await registry.osa(f'if application "{app}" is running then\n tell application "{app}" to player state as string\nelse\n "not running"\nend if', timeout=5)
    return out.strip() if code == 0 else ""


async def _music_app_state() -> str:
    return await _player_state("Music")


async def _heard() -> list[str]:
    """Everything playing now. Music and Spotify are asked directly: what they say counts over the sound system's
    entry, which stays for a while after a pause."""
    names = set(await playing_sources())
    for app, state in (("Music", await _music_app_state()), ("Spotify", await _player_state("Spotify"))):
        if state == "playing":
            names.add(app)
        elif state:
            names.discard(app)
    return sorted(names)


async def _pause_players(names: list[str]) -> None:
    for app in PLAYERS:
        if app in names:
            await registry.osa(f'tell application "{app}" to pause', timeout=5)


async def stop_media() -> str:
    before = await _heard()
    if not before:
        return "Nothing is playing right now."
    await _pause_players(before)
    for app in BROWSERS:
        if app in before:
            await pause_all_browser_media(app)
    # A browser takes a few seconds to report that its sound ended. Pressing Play/Pause meanwhile would start the
    # video again, so it gets that time first.
    for _ in range(5):
        await asyncio.sleep(0.6)
        left = await _heard()
        if not left:
            return f"Stopped the sound from {', '.join(before)}."
        if not any(b in left for b in BROWSERS):
            break
    # Still audible: press Play/Pause once more, which reaches whatever app holds the sound.
    await asyncio.to_thread(_press_play_pause)
    await asyncio.sleep(0.8)
    left = await _heard()
    if any(p in left for p in PLAYERS):                # the toggle may have resumed it
        await _pause_players(left)
        await asyncio.sleep(0.4)
        left = await _heard()
    if not left:
        return f"Stopped the sound from {', '.join(before)}."
    raise ToolError(f"I could not silence {', '.join(left)}. It may need a click on the page itself.")


register(Tool("stop_media", "Stop or pause whatever is playing on the Mac (a song or video in a browser, Spotify, Music, "
              "anything), and check that it is silent. Use for 'stop the song', 'stop the music', 'stop the video'. "
              "Not for stopping Jarvis's own speech.", schema(), "Music", 2, stop_media,
              lambda i: "Stopping the sound"))
