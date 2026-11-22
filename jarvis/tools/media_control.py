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

MEDIA_RE = re.compile(r"WebKit Media Playback|HTMLMediaElement|Media Playback", re.I)
PLAY_PAUSE_KEY = 16          # NX_KEYTYPE_PLAY on the Mac keyboard


async def playing_sources() -> list[str]:
    """Names of what holds media playback right now, from macOS's own power assertions."""
    code, out = await registry.zsh("pmset -g assertions", timeout=5)
    if code != 0:
        return []
    found = []
    for line in out.splitlines():
        if MEDIA_RE.search(line):
            m = re.search(r'named: "([^"]+)"', line)
            who = re.search(r"pid \d+\((\w+)\)", line)
            name = (who.group(1) if who else "") or "an app"
            if "Safari" in line or "WebKit" in line:
                name = "Safari"
            elif "Chrome" in line:
                name = "Google Chrome"
            found.append(name)
    return sorted(set(found))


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


async def _music_app_state() -> str:
    code, out = await registry.osa('if application "Music" is running then\n tell application "Music" to player state as string\nelse\n "not running"\nend if', timeout=5)
    return out.strip() if code == 0 else ""


async def stop_media() -> str:
    before = await playing_sources()
    music = await _music_app_state()
    if not before and music != "playing":
        return "Nothing is playing right now."
    if music == "playing":
        await registry.osa('tell application "Music" to pause', timeout=5)
    for app in ("Safari", "Google Chrome"):
        if any(app.split()[-1] in x or x == app for x in before) or (app == "Safari" and "Safari" in before):
            await pause_all_browser_media(app)
    await asyncio.sleep(0.6)
    if not await playing_sources() and await _music_app_state() != "playing":
        return f"Stopped the sound from {', '.join(before) or 'Music'}."
    # Still audible: press Play/Pause once more, which reaches whatever app holds the sound.
    await asyncio.to_thread(_press_play_pause)
    await asyncio.sleep(0.8)
    left = await playing_sources()
    if await _music_app_state() == "playing":          # the toggle may have resumed Music, which pmset cannot see
        await registry.osa('tell application "Music" to pause', timeout=5)
        await asyncio.sleep(0.4)
        if await _music_app_state() == "playing":
            left = sorted(set(left) | {"Music"})
    if not left:
        return f"Stopped the sound from {', '.join(before) or 'Music'}."
    raise ToolError(f"I could not silence {', '.join(left)}. It may need a click on the page itself.")


register(Tool("stop_media", "Stop or pause whatever is playing on the Mac (a song or video in a browser, Spotify, Music, "
              "anything), and check that it is silent. Use for 'stop the song', 'stop the music', 'stop the video'. "
              "Not for stopping Jarvis's own speech.", schema(), "Music", 2, stop_media,
              lambda i: "Stopping the sound"))
