"""Tool registry: definitions, permission levels, capability gates, logging."""
from __future__ import annotations

import asyncio
import subprocess
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Optional

from jarvis import actionlog
from jarvis.core import hub

MAX_RESULT = 4000
OFF_MESSAGE = "That is switched off on the dashboard."
DENIED_MESSAGE = "The user said no."


class ToolError(Exception):
    """Expected failure: the message goes back to Claude as an error result."""


@dataclass
class Tool:
    name: str
    description: str
    input_schema: dict
    group: str                                   # Music|Files|Apps|Web|System|Tasks
    level: int                                   # 1 automatic, 2 logged, 3 asks first
    handler: Callable[..., Awaitable[str]]
    summary: Callable[[dict], str] = field(default=lambda i: "")
    # Level 3 only. None = always ask. Otherwise ask only when this says the call is risky;
    # a call it clears runs as level 2 (logged, no question).
    ask: Optional[Callable[[dict], bool]] = None

    def must_ask(self, inp: dict) -> bool:
        if self.level < 3:
            return False
        if self.ask is None:
            return True
        try:
            return bool(self.ask(inp))
        except Exception:
            return True

    def describe(self, inp: dict) -> str:
        try:
            return self.summary(inp) or self.name
        except Exception:
            return self.name

    def definition(self) -> dict:
        return {"name": self.name, "description": self.description, "input_schema": self.input_schema}


REGISTRY: dict[str, Tool] = {}


def register(tool: Tool) -> Tool:
    REGISTRY[tool.name] = tool
    return tool


def schema(props: dict | None = None, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props or {}, "required": required or [],
            "additionalProperties": False}


def tool_params() -> list[dict]:
    """Anthropic tool definitions for groups that are on. Deterministic order (cache-friendly)."""
    return [t.definition() for t in sorted(REGISTRY.values(), key=lambda t: t.name)
            if hub.capabilities.get(t.group, True)]


async def execute(name: str, inp: dict | None) -> tuple[bool, str]:
    """Run one tool through the gates. Returns (ok, text for Claude). Always logs."""
    inp = inp if isinstance(inp, dict) else {}
    t = REGISTRY.get(name)
    if t is None:
        actionlog.log(name, inp, 0, "unknown", "no such tool")
        return False, f"Unknown tool: {name}"
    summary = t.describe(inp)
    if not hub.capabilities.get(t.group, True):
        actionlog.log(name, inp, t.level, "off", OFF_MESSAGE)
        hub.activity(f"{t.group} is off: skipped {summary}", "warn", t.level)
        return False, OFF_MESSAGE
    asks = t.must_ask(inp)
    level = t.level if (asks or t.level < 3) else 2
    if asks:
        allowed = await hub.ask_permission(summary, tool=name)
        if not allowed:
            actionlog.log(name, inp, level, "denied", DENIED_MESSAGE)
            return False, DENIED_MESSAGE
    try:
        result = await t.handler(**inp)
        result = str(result)
    except asyncio.CancelledError:
        actionlog.log(name, inp, level, "cancelled", "")
        raise
    except ToolError as e:
        actionlog.log(name, inp, level, "error", str(e))
        hub.activity(f"Could not: {summary}", "warn", level)
        return False, str(e)
    except Exception as e:  # noqa: BLE001
        msg = f"{type(e).__name__}: {e}"
        actionlog.log(name, inp, level, "error", msg)
        hub.activity(f"Failed: {summary}", "error", level)
        return False, f"Error: {msg}"
    actionlog.log(name, inp, level, "ok", result)
    hub.activity(summary, "tool", level)
    return True, result[:MAX_RESULT]


async def run(name: str, inp: dict | None = None) -> str:
    return (await execute(name, inp))[1]


# ---------------------------------------------------------------- subprocess layer
# Every tool shells out through these two functions, so tests can monkeypatch them.
def _sh_sync(args: list[str], timeout: float, shell_cmd: Optional[str]) -> tuple[int, str]:
    try:
        if shell_cmd is not None:
            p = subprocess.run(["/bin/zsh", "-lc", shell_cmd], capture_output=True, text=True,
                               timeout=timeout)
        else:
            p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout.strip() or p.stderr.strip())
    except subprocess.TimeoutExpired:
        return 124, "timed out"
    except Exception as e:  # noqa: BLE001
        return 1, str(e)


async def sh(args: list[str], timeout: float = 10.0) -> tuple[int, str]:
    return await asyncio.to_thread(_sh_sync, args, timeout, None)


async def zsh(command: str, timeout: float = 60.0) -> tuple[int, str]:
    return await asyncio.to_thread(_sh_sync, [], timeout, command)


async def osa(script: str, timeout: float = 10.0) -> tuple[int, str]:
    return await sh(["osascript", "-e", script], timeout)


def aq(s: str) -> str:
    """Quote a string for AppleScript."""
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ") + '"'
