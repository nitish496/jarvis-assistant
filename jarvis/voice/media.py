"""Cheap 'is something playing sound on this Mac' check.

is_media_playing() never blocks: it returns the cached answer and refreshes it in a
background thread at most every TTL seconds. Sources:
  * `pmset -g assertions` - coreaudiod holds an "audio-out" assertion while an app plays
    sound, and browsers / players hold a "Playing audio" assertion. Assertions owned by
    Jarvis itself (its `say` children) and by apps that keep an idle output open all day
    (IGNORE_PROCS) are skipped, otherwise the check would be permanently true.
  * Music.app / Spotify player state, but ONLY if the app is already running
    (asking an app that is not running would launch it).
"""
from __future__ import annotations

import os
import re
import subprocess
import threading
import time

from jarvis import light

TTL = 2.0
TTL_LIGHT = 5.0             # each check starts three small programs
IGNORE_PROCS = ("claude", "corespeechd", "jarvis", "say", "siriknowledged", "assistantd")

_cache = {"t": 0.0, "v": False}
_lock = threading.Lock()
_refreshing = False

_HEAD = re.compile(r"^\s+pid (\d+)\((.*?)\):")
_CREATED = re.compile(r"created for pid: (\d+)", re.I)


def _proc_name(pid: int) -> str:
    try:
        return subprocess.run(["ps", "-p", str(pid), "-o", "comm="], capture_output=True,
                              text=True, timeout=1).stdout.strip().lower()
    except Exception:
        return ""


def _is_own(pid: int) -> bool:
    """True for this process and its children (our `say` subprocesses)."""
    if pid == os.getpid():
        return True
    try:
        ppid = subprocess.run(["ps", "-p", str(pid), "-o", "ppid="], capture_output=True,
                              text=True, timeout=1).stdout.strip()
        return ppid == str(os.getpid())
    except Exception:
        return False


def _ignored(pid: int, name: str = "") -> bool:
    if _is_own(pid):
        return True
    n = (name or _proc_name(pid)).lower()
    return any(k in n for k in IGNORE_PROCS)


def parse_assertions(out: str) -> bool:
    """True if the `pmset -g assertions` text shows some other app playing audio."""
    blocks: list[tuple[int, str, list[str]]] = []
    for line in out.splitlines():
        m = _HEAD.match(line)
        if m:
            blocks.append((int(m.group(1)), m.group(2), [line]))
        elif blocks and line.startswith(("\t", "    ")) and line.strip():
            blocks[-1][2].append(line)
    for pid, owner, lines in blocks:
        text = "\n".join(lines).lower()
        if '"playing audio"' in text:
            if not _ignored(pid, owner):
                return True
        elif "audio-out" in text and "coreaudiod" in owner.lower():
            m = _CREATED.search(text)
            if m and not _ignored(int(m.group(1))):
                return True
    return False


def _player_state(app: str) -> bool:
    try:
        if subprocess.run(["pgrep", "-x", app], capture_output=True, timeout=1).returncode != 0:
            return False                       # not running: never launch it
        s = subprocess.run(["osascript", "-e", f'tell application "{app}" to get player state as string'],
                           capture_output=True, text=True, timeout=2).stdout.strip()
        return s == "playing"
    except Exception:
        return False


def _check() -> bool:
    try:
        out = subprocess.run(["pmset", "-g", "assertions"], capture_output=True, text=True,
                             timeout=2).stdout
        if parse_assertions(out):
            return True
    except Exception:
        pass
    return _player_state("Music") or _player_state("Spotify")


def _refresh() -> None:
    global _refreshing
    try:
        v = _check()
    except Exception:
        v = False
    with _lock:
        _cache["v"], _cache["t"] = v, time.time()
        _refreshing = False


def is_media_playing() -> bool:
    """Cached answer; kicks off a background refresh when older than TTL. Never blocks."""
    global _refreshing
    with _lock:
        age = time.time() - _cache["t"]
        stale = age >= TTL and (age >= TTL_LIGHT or not light.on())
        if stale and not _refreshing:
            _refreshing = True
            threading.Thread(target=_refresh, daemon=True, name="media-check").start()
        return _cache["v"]


def is_media_playing_now() -> bool:
    """Blocking, uncached (for scripts and tests)."""
    return _check()
