"""Keep tabs on a Claude Code session in the Claude desktop app while it works.

No screen reading: the desktop app keeps a small file per session (title, live log file, turns
completed, last activity) under ~/Library/Application Support/Claude/claude-code-sessions, and the
session's own log is a JSON-lines file under ~/.claude/projects. Jarvis reads both every few seconds:
what the session is doing goes to the activity feed, and when its turn ends (finished, or asking
him something) Jarvis says so aloud, once. Nothing is clicked or typed by the watcher.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import time
from pathlib import Path

from . import config
from .core import hub as _hub, keep

SESSIONS = Path(os.path.expanduser("~/Library/Application Support/Claude/claude-code-sessions"))
PROJECTS = Path(os.path.expanduser("~/.claude/projects"))
EVERY = 15.0                 # seconds between looks
GIVE_UP = 6 * 3600           # stop watching after this long without a finished turn being heard
IDLE_STOP = 3600             # after a turn ends, keep watching this long for more turns

_watch: "Watch | None" = None
CONTEXT_WINDOW = config._number("JARVIS_CONTEXT_WINDOW", 1000000, int)   # tokens; Sonnet 5.5 is a 1M window
COMPACT_AT = config._number("JARVIS_COMPACT_AT", 0.40)             # compact when fuller than this
COMPACT_WAIT = 600                                                     # seconds to wait for /compact to finish


def context_fraction(meta: dict, projects: Path = PROJECTS) -> float:
    """How full the session's context is: the last answer's input (fresh + cached) over the window."""
    path = log_path(meta, projects)
    if not path or not path.exists():
        return 0.0
    last = None
    try:
        with path.open("rb") as fh:
            fh.seek(max(0, path.stat().st_size - 2_000_000))   # the end of the file is enough
            for line in fh.read().splitlines():
                if b'"usage"' not in line:
                    continue
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                u = (d.get("message") or {}).get("usage")
                if d.get("type") == "assistant" and u:
                    last = u
    except OSError:
        return 0.0
    if not last:
        return 0.0
    used = (last.get("input_tokens") or 0) + (last.get("cache_read_input_tokens") or 0) \
        + (last.get("cache_creation_input_tokens") or 0)
    return used / CONTEXT_WINDOW


async def wait_for_turn_end(title: str, after_turns: int, timeout: float = COMPACT_WAIT) -> bool:
    """Wait until the session has finished one more turn than after_turns (e.g. /compact is done)."""
    end = time.time() + timeout
    while time.time() < end:
        await asyncio.sleep(5)
        hit = find_session(title)
        if hit and int(hit[1].get("completedTurns") or 0) > after_turns:
            return True
    return False


def turns_now(title: str) -> int | None:
    hit = find_session(title)
    return int(hit[1].get("completedTurns") or 0) if hit else None


def find_session(title: str, root: Path = SESSIONS) -> tuple[Path, dict] | None:
    """The newest non-archived session whose title contains these words."""
    want = " ".join(title.lower().split())
    best = None
    for f in root.glob("*/*/local_*.json"):
        try:
            meta = json.loads(f.read_text())
        except Exception:
            continue
        if meta.get("isArchived") or want not in " ".join(str(meta.get("title", "")).lower().split()):
            continue
        if best is None or meta.get("lastActivityAt", 0) > best[1].get("lastActivityAt", 0):
            best = (f, meta)
    return best


def log_path(meta: dict, projects: Path = PROJECTS) -> Path | None:
    cwd = meta.get("cwd") or ""
    sid = meta.get("cliSessionId") or meta.get("lastAssistantCliSessionId")
    if not cwd or not sid:
        return None
    return projects / re.sub(r"[^A-Za-z0-9]", "-", cwd) / f"{sid}.jsonl"


def read_new(path: Path, offset: int) -> tuple[list[dict], int]:
    """Whole new lines appended since offset."""
    try:
        size = path.stat().st_size
        if size < offset:
            offset = 0                                  # a new log file: read it from the start
        with path.open("rb") as fh:
            fh.seek(offset)
            data = fh.read(size - offset)
    except OSError:
        return [], offset
    end = data.rfind(b"\n") + 1                         # leave a half-written last line for next time
    out = []
    for line in data[:end].splitlines():
        try:
            out.append(json.loads(line))
        except Exception:
            continue
    return out, offset + end


def _say_short(text: str, n: int = 2) -> str:
    text = re.sub(r"[`*_#>|]", "", " ".join(text.split()))
    parts = re.split(r"(?<=[.!?])\s+", text)
    return " ".join(parts[:n])[:300]


def digest(entries: list[dict]) -> dict:
    """What happened in these log lines: steps taken, the last thing said, errors, turn end."""
    steps, last_text, errors, ended = [], "", 0, False
    for e in entries:
        kind = e.get("type")
        if kind == "system" and e.get("subtype") == "stop_hook_summary":
            ended = True
        content = (e.get("message") or {}).get("content")
        if not isinstance(content, list):
            continue
        for c in content:
            if not isinstance(c, dict):
                continue
            if kind == "assistant" and c.get("type") == "text" and c.get("text", "").strip():
                last_text, ended = c["text"].strip(), False
            elif kind == "assistant" and c.get("type") == "tool_use":
                inp = c.get("input") or {}
                steps.append(str(inp.get("description") or inp.get("command") or c.get("name", "a step"))[:90])
                ended = False
            elif kind == "user" and c.get("type") == "tool_result" and c.get("is_error"):
                errors += 1
    return {"steps": steps, "last_text": last_text, "errors": errors, "ended": ended}


class Watch:
    def __init__(self, title: str, label: str = "the session"):
        self.title, self.label = title, label
        self.started = self.turn_started = time.time()
        self.turns0 = None
        self.offset = 0
        self.path: Path | None = None
        self.steps: list[str] = []
        self.last_text = ""
        self.turn_text = ""                             # what it said in the turn still going (not an older one)
        self.errors = 0
        self.done_at = 0.0
        self.pending = ""                               # a line still to be said when he is free
        self.state = "starting"
        self.task: asyncio.Task | None = None

    def baseline(self) -> bool:
        """Take note of where the session is now, before the message goes in."""
        hit = find_session(self.title)
        if not hit:
            return False
        meta = hit[1]
        self.turns0 = int(meta.get("completedTurns") or 0)
        self.path = log_path(meta)
        try:
            self.offset = self.path.stat().st_size if self.path else 0
        except OSError:
            self.offset = 0
        return True

    def poll(self) -> str:
        """One look. Returns a line to say aloud, or ''."""
        hit = find_session(self.title)
        if not hit:
            return ""
        meta = hit[1]
        path = log_path(meta)
        if path != self.path:                           # the app moved the session to a new log file
            self.path, self.offset = path, 0
        if self.path:
            entries, self.offset = read_new(self.path, self.offset)
            d = digest(entries)
            for s in d["steps"]:
                self.steps.append(s)
                _hub.activity(f"{self.label.capitalize()}: {s}", "tool")
            self.errors += d["errors"]
            if d["last_text"]:
                self.last_text = self.turn_text = d["last_text"]
            if d["steps"] or d["last_text"]:            # new work since the last look, not what a finished turn left
                self.state = "working"
                if self.done_at and not d["ended"]:     # a new turn after one that ended: watch it to its end too
                    self.done_at, self.turn_started = 0.0, time.time()
        turns = int(meta.get("completedTurns") or 0)
        if self.turns0 is not None and turns > self.turns0:
            self.turns0 = turns
            self.done_at = time.time()
            # Only words from this turn: a turn that ends with no new text must not repeat the last one
            # (an old question would make it sound as if it were still waiting for him).
            said = _say_short(self.turn_text) if self.turn_text else ""
            self.turn_text = ""
            if said.rstrip().endswith("?") or meta.get("interruptedAwaitingPerson"):
                self.state = "asking"
                return f"Sir, Claude Code is waiting for you on {self.label}. It asks: {said}"
            self.state = "paused"
            return f"Sir, Claude Code has stopped working on {self.label}. It says: {said}" if said else \
                f"Sir, Claude Code has stopped working on {self.label}."
        return ""

    async def run(self, hub=None) -> None:
        from . import autopilot
        hub = hub or _hub
        try:
            while True:
                await asyncio.sleep(EVERY)
                line = self.poll() or self.pending
                if line:
                    if not autopilot.may_speak(hub):     # he is mid-request: say it at the next look
                        self.pending = line
                    else:
                        self.pending = ""
                        hub.activity(line, "ask")
                        hub.say("jarvis", line)
                        hub.emit("announce", text=line)
                now = time.time()
                if (self.done_at and now - self.done_at > IDLE_STOP and not self.pending) or \
                        (not self.done_at and now - self.turn_started > GIVE_UP):
                    self.state = "stopped"
                    return
        except asyncio.CancelledError:
            self.state = "stopped"
            raise

    def status(self) -> str:
        mins = int((time.time() - self.started) // 60)
        head = {"starting": f"I sent it {mins} minutes ago and the session has not started on it yet.",
                "working": f"Claude Code has been on {self.label} for {mins} minutes.",
                "asking": f"Claude Code is waiting for his answer on {self.label}.",
                "paused": f"Claude Code finished its turn on {self.label}.",
                "stopped": f"I have stopped watching {self.label}."}[self.state]
        bits = [head, f"Steps so far: {len(self.steps)}."]
        if self.steps:
            bits.append(f"Latest: {self.steps[-1]}.")
        if self.errors:
            bits.append(f"{self.errors} step{'s' if self.errors != 1 else ''} hit an error along the way.")
        if self.last_text:
            bits.append(f"Its last words: {_say_short(self.last_text)}")
        return " ".join(bits)


def start(title: str, label: str = "the session") -> Watch | None:
    """Begin watching (call before sending, so the turn count is taken first)."""
    global _watch
    if _watch and _watch.task and not _watch.task.done():
        _watch.task.cancel()
    w = Watch(title, label)
    if not w.baseline():
        return None
    w.task = keep(asyncio.ensure_future(w.run()))
    _watch = w
    return w


def stop() -> None:
    if _watch and _watch.task and not _watch.task.done():
        _watch.task.cancel()


# ---------------------------------------------------------------- tool

from .tools.registry import Tool, register, schema  # noqa: E402


async def claude_task_status() -> str:
    if _watch is None:
        return "I am not keeping tabs on any Claude Code session right now."
    if _watch.task is None or _watch.task.done():
        _watch.state = "stopped" if _watch.state not in ("paused", "asking") else _watch.state
    return _watch.status()


register(Tool("claude_task_status", "How the Claude Code job Jarvis is keeping tabs on is going (e.g. the video "
              "being made): steps so far, latest step, errors, its last words, whether it waits for him.",
              schema({}, []), "Apps", 1, claude_task_status, lambda i: "Checking on the Claude Code job"))
