"""Music.app control through AppleScript, with a YouTube fallback and a no-model fast path."""
from __future__ import annotations

import asyncio
import re
import urllib.parse
import urllib.request
from typing import Optional

from jarvis.tools import registry
from jarvis.tools.registry import Tool, ToolError, aq, register, schema

BROWSERS = ["Safari", "Google Chrome", "Brave Browser", "Arc", "Microsoft Edge", "Firefox"]
_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
       "(KHTML, like Gecko) Version/17.0 Safari/605.1.15")


# ---------------------------------------------------------------- YouTube (ported from mac_control.py)
def _unescape(title: str) -> str:
    """Turn the \\uXXXX escapes of YouTube's embedded JSON into characters; other text stays as it is."""
    return re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m[1], 16)), title)


def _yt_search(query: str) -> list:
    req = urllib.request.Request(
        "https://www.youtube.com/results?search_query=" + urllib.parse.quote(query),
        headers={"User-Agent": _UA, "Accept-Language": "en-US,en;q=0.9"})
    html = urllib.request.urlopen(req, timeout=8).read().decode("utf-8", "replace")
    hits = re.findall(r'"videoRenderer":\{"videoId":"([\w-]{11})".*?"title":\{"runs":\[\{"text":"(.*?)"\}', html)
    seen, out = set(), []
    for vid, title in hits:
        if vid not in seen:
            seen.add(vid)
            out.append((vid, _unescape(title)))
    return out[:10]


async def _browser() -> Optional[str]:
    code, front = await registry.osa('tell application "System Events" to get name of first process '
                                     'whose frontmost is true')
    code2, running = await registry.osa('tell application "System Events" to get name of every process '
                                        'whose background only is false')
    names = [n.strip() for n in running.split(",")] if code2 == 0 else []
    if code == 0 and front.strip() in BROWSERS:
        return front.strip()
    return next((b for b in BROWSERS if b in names), None)


async def play_youtube(query: str) -> str:
    try:
        hits = await asyncio.to_thread(_yt_search, query)
    except Exception as e:  # noqa: BLE001
        raise ToolError(f"YouTube search failed: {e}")
    if not hits:
        raise ToolError(f"No results for {query}.")
    vid, title = hits[0]
    url = f"https://www.youtube.com/watch?v={vid}"
    browser = await _browser()
    code, out = await registry.sh(["open", "-a", browser, url] if browser else ["open", url])
    if code != 0:
        raise ToolError(f"Could not open the video: {out}")
    return f"Playing {title} from YouTube."


# ---------------------------------------------------------------- Music.app
async def _running() -> bool:
    code, out = await registry.osa('tell application "System Events" to (name of processes) contains "Music"')
    return code == 0 and out.strip().lower() == "true"


async def play_song(query: str, source: str = "auto") -> str:
    query = (query or "").strip()
    if not query:
        return await resume_music()
    if source != "youtube":
        script = f'''tell application "Music"
set q to {aq(query)}
set r to {{}}
try
set r to (every track of library playlist 1 whose name contains q)
end try
if (count of r) = 0 then
try
set r to (every track of library playlist 1 whose artist contains q)
end try
end if
if (count of r) = 0 then
try
set r to (every track of library playlist 1 whose album contains q)
end try
end if
if (count of r) = 0 then return "NOTFOUND"
play (item 1 of r)
delay 0.3
return (name of current track) & " by " & (artist of current track)
end tell'''
        code, out = await registry.osa(script, timeout=20)
        if code == 0 and out and not out.startswith("NOTFOUND"):
            return f"Playing {out}."
        if source == "library":
            raise ToolError(f"{query} is not in the music library.")
    return await play_youtube(query)


async def _simple(verb: str, ok: str) -> str:
    if not await _running():
        return "Music is not playing."
    code, out = await registry.osa(f'tell application "Music" to {verb}')
    if code != 0:
        raise ToolError(f"Music could not do that: {out}")
    return ok


async def pause_music() -> str:
    return await _simple("pause", "Paused.")


async def resume_music() -> str:
    code, out = await registry.osa('tell application "Music" to play')
    if code != 0:
        raise ToolError(f"Music could not play: {out}")
    return "Resumed."


async def next_track() -> str:
    return await _simple("next track", "Skipped.")


async def previous_track() -> str:
    return await _simple("previous track", "Went back.")


async def stop_music() -> str:
    return await _simple("stop", "Stopped.")


async def now_playing() -> str:
    if not await _running():
        return "Music is not running."
    code, out = await registry.osa('''tell application "Music"
if player state is playing then
return "Playing: " & (name of current track) & " by " & (artist of current track)
else
return "Not playing."
end if
end tell''')
    return out if code == 0 else "Nothing is playing."


async def set_volume(level: Optional[int] = None, change: Optional[int] = None) -> str:
    if level is None and change is None:
        raise ToolError("Give either level (0-100) or change.")
    if level is None:
        code, out = await registry.osa("output volume of (get volume settings)")
        try:
            cur = int(out.strip())
        except ValueError:
            cur = 50
        level = cur + int(change)
    level = max(0, min(100, int(level)))
    code, out = await registry.osa(f"set volume output volume {level}")
    if code != 0:
        raise ToolError(f"Could not set the volume: {out}")
    return f"Volume {level}."


# ---------------------------------------------------------------- registration
_G = "Music"
register(Tool("play_song", "Play a song, artist or album. Searches the Music library first, then falls back "
              "to the top YouTube result. Empty query resumes. source: auto, library or youtube.",
              schema({"query": {"type": "string"}, "source": {"type": "string", "enum": ["auto", "library", "youtube"]}},
                     ["query"]), _G, 1, play_song, lambda i: f"Playing {i.get('query', '')}"))
register(Tool("pause_music", "Pause the music.", schema(), _G, 1, pause_music, lambda i: "Pausing music"))
register(Tool("resume_music", "Resume the music.", schema(), _G, 1, resume_music, lambda i: "Resuming music"))
register(Tool("next_track", "Skip to the next song.", schema(), _G, 1, next_track, lambda i: "Skipping to the next song"))
register(Tool("previous_track", "Go back to the previous song.", schema(), _G, 1, previous_track,
              lambda i: "Going to the previous song"))
register(Tool("stop_music", "Stop the music.", schema(), _G, 1, stop_music, lambda i: "Stopping music"))
register(Tool("now_playing", "Say what song is playing.", schema(), _G, 1, now_playing, lambda i: "Checked what is playing"))
register(Tool("set_volume", "Set the Mac output volume to level 0-100, or change it by a relative amount "
              "(change=10 is louder, -10 is quieter).",
              schema({"level": {"type": "integer", "minimum": 0, "maximum": 100},
                      "change": {"type": "integer", "minimum": -100, "maximum": 100}}),
              _G, 2, set_volume,
              lambda i: f"Setting volume to {i['level']}" if i.get("level") is not None else "Changing the volume"))


# ---------------------------------------------------------------- fast path
def _norm(text: str) -> str:
    from jarvis import textnorm
    return textnorm.clean(text, "'%-")


_PAUSE = {"pause", "pause music", "pause the music", "pause it", "pause the song", "pause playback",
          "పాట పాజ్ చేయి", "మ్యూజిక్ పాజ్ చేయి", "పాజ్", "పాట ఆపు", "మ్యూజిక్ ఆపు", "गाना रोको", "म्यूजिक रोको", "गाना पॉज़ करो"}
_RESUME = {"resume", "resume music", "resume the music", "continue", "continue music", "unpause",
           "play", "play music", "play the music", "continue playing", "keep playing", "resume playing",
           "మళ్ళీ ప్లే చేయి", "మ్యూజిక్ ప్లే చేయి", "పాట ప్లే చేయి", "गाना चलाओ", "म्यूजिक चलाओ"}
_NEXT = {"skip", "next", "next song", "next track", "skip song", "skip this", "skip this song", "skip track",
         "skip it", "play next", "play the next song",
         "నెక్స్ట్ సాంగ్", "నెక్స్ట్ పాట", "తరువాత పాట", "ఇంకో పాట", "अगला गाना", "अगला"}
_PREV = {"previous", "previous song", "previous track", "go back", "last song", "play previous",
         "play the previous song", "go to the previous song",
         "ముందు పాట", "ప్రివియస్ సాంగ్", "పాత పాట", "पिछला गाना", "पिछला"}
_STOP = {"stop music", "stop the music", "stop playing", "stop the song", "stop playing music", "stop song",
         "పాట స్టాప్ చేయి", "మ్యూజిక్ స్టాప్ చేయి", "गाना बंद करो", "म्यूजिक बंद करो"}
_UP = {"volume up", "louder", "turn it up", "turn up the volume", "increase volume", "increase the volume",
       "raise the volume", "turn the volume up",
       "వాల్యూమ్ పెంచు", "సౌండ్ పెంచు", "సౌండ్ పెంచండి", "आवाज़ बढ़ाओ", "आवाज बढ़ाओ", "वॉल्यूम बढ़ाओ"}
_DOWN = {"volume down", "quieter", "turn it down", "turn down the volume", "decrease volume",
         "decrease the volume", "lower the volume", "turn the volume down",
         "వాల్యూమ్ తగ్గించు", "సౌండ్ తగ్గించు", "సౌండ్ తగ్గించండి", "आवाज़ कम करो", "आवाज कम करो", "वॉल्यूम कम करो"}


def _in_his_language(said: str, english: str, telugu: str, hindi: str) -> str:
    """The short reply in the script he spoke: Telugu letters, Devanagari, else English."""
    if any("\u0c00" <= c <= "\u0c7f" for c in said):
        return telugu
    if any("\u0900" <= c <= "\u097f" for c in said):
        return hindi
    return english


async def _music_paused() -> bool:
    if not await _running():
        return False
    code, out = await registry.osa('tell application "Music" to return (player state as string)', timeout=5)
    return code == 0 and "paused" in out.lower()


async def try_direct(text: str) -> Optional[str]:
    """Handle plain music/volume commands locally. Returns the short spoken reply, or None
    if this is not a music command (then the model gets it)."""
    t = _norm(text)
    if not t:
        return None
    call: Optional[tuple[str, dict]] = None
    reply_ok = ""
    if t in _PAUSE:
        call, reply_ok = ("pause_music", {}), "Paused."
    elif t in _RESUME:
        # "continue" on its own usually means "go on with what you were saying". It is a music command
        # only when Music really is paused right now.
        if t == "continue" and not await _music_paused():
            return None
        call, reply_ok = ("resume_music", {}), "Resumed."
    elif t in _NEXT:
        call, reply_ok = ("next_track", {}), "Skipped."
    elif t in _PREV:
        call, reply_ok = ("previous_track", {}), "Back."
    elif t in _STOP:
        call, reply_ok = ("stop_music", {}), "Stopped."
    elif t in _UP:
        call, reply_ok = ("set_volume", {"change": 10}), "Louder."
    elif t in _DOWN:
        call, reply_ok = ("set_volume", {"change": -10}), "Quieter."
    else:
        m = re.fullmatch(r"(?:set )?(?:the )?volume (?:to |at )?(\d{1,3})(?: ?%| percent)?", t) or \
            re.fullmatch(r"set (?:it )?to (\d{1,3})(?: ?%| percent)? volume", t)
        if m:
            lvl = max(0, min(100, int(m[1])))
            call, reply_ok = ("set_volume", {"level": lvl}), f"Volume {lvl}."
        else:
            m = re.fullmatch(r"(?:please )?(?:play|put on) (.+)", t)
            if m:
                q = m[1].strip()
                q = re.sub(r"^(?:me |some |the song |the track |song |music by )", "", q).strip()
                src = "auto"
                m2 = re.fullmatch(r"(.+?) (?:on|from|in) (youtube|you tube)", q)
                if m2:
                    q, src = m2[1].strip(), "youtube"
                m2 = re.fullmatch(r"(.+?) (?:on|from|in) (?:apple )?music", q)
                if m2:
                    q, src = m2[1].strip(), "library"
                if q:
                    call, reply_ok = ("play_song", {"query": q, "source": src}), f"Playing {q}."
    if call is None:
        return None
    ok, out = await registry.execute(*call)
    if ok:
        if out.startswith("Music is not"):
            return _in_his_language(text, "Nothing is playing.", "ఏ పాటా ప్లే అవ్వడం లేదు సర్.", "कुछ नहीं चल रहा है।")
        return _in_his_language(text, reply_ok, "సరే సర్.", "ठीक है।") if not reply_ok.startswith(("Playing", "Volume")) else reply_ok
    return out
