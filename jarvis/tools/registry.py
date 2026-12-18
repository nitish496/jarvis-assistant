"""Tool registry: definitions, permission levels, capability gates, logging."""
from __future__ import annotations

import asyncio
import contextvars
import subprocess
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Optional

from jarvis import actionlog
from jarvis.core import hub

MAX_RESULT = 4000
OFF_MESSAGE = "That is switched off on the dashboard."
DENIED_MESSAGE = "The user said no."


REPEAT_REFUSAL = "Stopped: this exact action was already done"     # how the repeat guard's refusal starts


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
    # Level 3: None = always ask. Otherwise ask only when this says the call is risky;
    # a call it clears runs as level 2 (logged, no question). A level 1 or 2 tool with an ask
    # asks only when this says the call is risky (it never asks otherwise).
    ask: Optional[Callable[[dict], bool]] = None

    def must_ask(self, inp: dict) -> bool:
        if self.level < 3 and self.ask is None:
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
RECENT_OK: list[tuple[str, dict]] = []       # successful actions in this turn (for saving a recipe)
LAST_TURN_OK: list[tuple[str, dict]] = []    # the previous turn's actions: "save that as a recipe" is usually said next
RECENT_MAX = 40
# Saving is not part of the job being saved, and loading a skill or noting a fact is bookkeeping, not a step
# to replay. Left out of the record, they also do not hide the previous turn's job from "save that".
NOT_RECORDED = {"save_recipe", "save_routine", "use_skill", "remember_fact", "forget_fact", "pin_fact"}
_TURN = contextvars.ContextVar("jarvis_turn", default=0)   # which request a tool call belongs to (0: none)
_turn_id = 0
_cut = {"now": False, "last": False}         # a list that grew past RECENT_MAX is not the whole job


def new_turn() -> None:
    """Called at the start of each request. The previous turn's actions become LAST_TURN_OK even when there were
    none, so "save that" never reaches back past a turn that did nothing. Only tool calls made while this request
    runs are recorded, not those of background jobs or tasks left over from an earlier request."""
    global _turn_id
    LAST_TURN_OK[:] = RECENT_OK
    _cut["last"] = _cut["now"]
    RECENT_OK.clear()
    _cut["now"] = False
    _turn_id += 1
    _TURN.set(_turn_id)


def recorded_actions() -> list[tuple[str, dict]]:
    """The actions a recipe saved now should replay: this turn's, or else the previous turn's. Empty when that list
    was cut short, because replaying part of a job and saying it is done would be wrong."""
    from jarvis.tools.recipe_tools import READS
    if any(not READS.search(n) for n, _ in RECENT_OK):      # this turn did something (a look-up alone is not a job)
        return [] if _cut["now"] else list(RECENT_OK)
    return [] if _cut["last"] else list(LAST_TURN_OK)


def _record(name: str, inp: dict) -> None:
    if name in NOT_RECORDED or _TURN.get() != _turn_id or not _turn_id:
        return
    from jarvis import jobs
    if jobs.current_job():                 # a background job started during this request is not part of its work
        return
    RECENT_OK.append((name, dict(inp)))
    if len(RECENT_OK) > RECENT_MAX:
        _cut["now"] = True
        del RECENT_OK[:-RECENT_MAX]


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


# Actions that always ask him first, whatever their normal level: anything that sends to another person,
# deletes, or runs a shell command. A policy in one place, so it is easy to check.
ALWAYS_ASK = {"send_mail", "send_reply", "whatsapp_send", "whatsapp_delete_last", "instagram_send", "send_draft",
              "send_message", "move_to_trash", "trash_mail", "run_command", "delete_task"}

_recent: list[tuple[float, str, str]] = []
NO_REPEAT = {"type_text": 1, "ask_site": 1, "ask_claude_app": 1, "click_on_screen": 2}   # repeats = stuck
REPEAT_WINDOW = 120.0


def _repeated(name: str, inp: dict) -> str:
    """The same action with the same input, again and again, means the model is stuck in a loop
    (it typed "Make a video." eight times into the wrong window). Stop it and make it say so."""
    import json
    import time
    now = time.time()
    sig = json.dumps(inp, sort_keys=True, default=str)
    _recent[:] = [r for r in _recent if now - r[0] < REPEAT_WINDOW]
    seen = sum(1 for _, n, sgn in _recent if n == name and sgn == sig)
    _recent.append((now, name, sig))
    limit = NO_REPEAT.get(name, 0)
    if limit and seen >= limit:
        return (REPEAT_REFUSAL + " in the last two minutes and did not get the "
                "result. Do not try it again. Tell him plainly what you did and what went wrong.")
    return ""


# Tools that act on what is on screen or type into apps: the screen edge glows while they run.
GLOW_TOOLS = {"look_at_screen", "click_on_screen", "click_menu", "status_item", "type_text", "type_into_box", "press_keys",
              "current_page", "whatsapp_read", "whatsapp_send", "whatsapp_delete_last"}


def learned_yes(t: "Tool") -> bool:
    """He has said yes to this tool often enough that it no longer asks (see approvals). Never for ALWAYS_ASK
    actions or phone actions, and only for tools that ask by level."""
    from jarvis import approvals
    return (t.name not in ALWAYS_ASK and t.level == 3 and not t.name.startswith("phone_")
            and approvals.can_skip(t.name))


async def needs_ok(name: str, inp: dict) -> bool:
    """Would running this ask the user first? The same answer execute() acts on, for callers that cannot ask."""
    t = REGISTRY.get(name)
    if t is None:
        return False
    asks = name in ALWAYS_ASK or await asyncio.to_thread(t.must_ask, inp)
    return asks and not learned_yes(t)


async def execute(name: str, inp: dict | None) -> tuple[bool, str]:
    """Run one tool through the gates. Returns (ok, text for Claude). Always logs."""
    if name not in GLOW_TOOLS:
        return await _execute(name, inp)
    from jarvis import glow_control
    glow_control.on()
    try:
        return await _execute(name, inp)
    finally:
        glow_control.off()


async def _execute(name: str, inp: dict | None) -> tuple[bool, str]:
    inp = inp if isinstance(inp, dict) else {}
    t = REGISTRY.get(name)
    if t is None:
        actionlog.log(name, inp, 0, "unknown", "no such tool")
        return False, f"Unknown tool: {name}"
    summary = t.describe(inp)
    from jarvis import jobs
    job = jobs.current_job()
    job_ok = False
    if job:
        try:
            jobs.check_step(job)
        except jobs.JobStopped as e:
            return False, str(e)
        if name in ALWAYS_ASK or await asyncio.to_thread(t.must_ask, inp):
            from jarvis import agents
            if not await agents.await_approval(job, name, inp, summary):
                return False, "The user did not allow that step, so it was skipped. Carry on without it."
            job_ok = True                                  # allowed by the user for this job: no second question
    if job:
        jobs.log(job, f"Doing: {summary}")
    again = _repeated(name, inp)
    if again:
        actionlog.log(name, inp, t.level, "blocked", again)
        hub.activity(f"Stopped a repeat: {summary}", "warn", t.level)
        return False, again
    if not hub.capabilities.get(t.group, True):
        actionlog.log(name, inp, t.level, "off", OFF_MESSAGE)
        hub.activity(f"{t.group} is off: skipped {summary}", "warn", t.level)
        return False, OFF_MESSAGE
    asks = (await asyncio.to_thread(t.must_ask, inp) or name in ALWAYS_ASK) and not job_ok
    level = t.level if (asks or t.level < 3) else 2
    if asks and learned_yes(t):
        asks = False                                   # you have said yes to this many times: no question
        hub.activity(f"Did without asking (you always said yes): {summary}", "tool", 2)
    if asks:
        allowed = await hub.ask_permission(summary, tool=name)
        if name not in ALWAYS_ASK:
            from jarvis import approvals
            approvals.record(name, bool(allowed))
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
        if job:
            jobs.log(job, f"Could not: {summary}. {str(e)[:140]}")
        hub.activity(f"Could not: {summary}", "warn", level)
        return False, str(e)
    except Exception as e:  # noqa: BLE001
        msg = f"{type(e).__name__}: {e}"
        actionlog.log(name, inp, level, "error", msg)
        if job:
            jobs.log(job, f"Failed: {summary}. {msg[:140]}")
        hub.activity(f"Failed: {summary}", "error", level)
        return False, f"Error: {msg}"
    actionlog.log(name, inp, level, "ok", result)
    _record(name, inp)
    if job:
        jobs.log(job, f"Done: {summary}. {result[:140]}")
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
