"""
Jarvis core: the one shared object every part talks through.

    from jarvis.core import hub

Parts (each owns its own files, and only meets the others here):
  brain     - Claude + tools.          Reads commands, sets state, logs activity.
  voice     - mic, wake word, STT, TTS. Submits commands, speaks replies.
  server    - dashboard HTTP + WebSocket. Mirrors every event to the browser.
  menubar   - tray icon, launch at login.

Everything is asyncio on ONE event loop (hub.loop). Code running in other
threads (audio callbacks, hotkey listener, rumps) must use the *_threadsafe
helpers.

EVENTS (dicts sent to every subscriber, and to the dashboard as JSON):
  {"type":"state",      "state": one of STATES, "detail": str}
  {"type":"activity",   "id": int, "ts": float, "text": str, "kind": "info|tool|warn|error|ask", "level": 1|2|3|None}
  {"type":"transcript", "role": "user|jarvis", "text": str, "source": "voice|typed|hotkey", "final": bool}
  {"type":"permission", "id": str, "summary": str, "tool": str, "status": "pending|allowed|denied|expired",
                         "detail": str}          # everything being approved; "" when the summary already says it all
  {"type":"tasks",      "tasks": [ {id,title,done,due,created} ... ]}
  {"type":"capabilities","groups": {name: bool}}
  {"type":"listening",  "paused": bool}
  {"type":"stop"}                                  # Stop All was triggered
Any part may add new event types; unknown types must be ignored by listeners.
"""
from __future__ import annotations

import asyncio
import itertools
import re
import time
import uuid
from typing import Any, Awaitable, Callable, Optional

STATES = ("idle", "listening", "thinking", "speaking", "waiting_permission")
CAPABILITY_GROUPS = ("Music", "Files", "Apps", "Web", "Mail", "Personal", "Screen", "System", "Tasks")
# The answers to a waiting question. The brain uses the same lists, so a typed "yes please" or a Telugu "సరే"
# answers it here instead of cancelling it (anything else goes through interrupt(), which denies the question).
# The voice part uses them too.
YES_WORDS = {"yes", "yeah", "yep", "yup", "confirm", "do it", "go ahead", "okay", "ok", "sure", "allow", "proceed",
             "yes please", "approved", "approve", "confirmed",
             "absolutely", "definitely", "of course", "go for it", "go on",
             "అవును", "సరే", "ఓకే", "చేయి", "చెయ్యి", "తప్పకుండా", "హాన్", "పంపు", "అలాగే",
             "हाँ", "हां", "जी", "ठीक है", "कर दो", "जी हाँ", "भेज दो", "ज़रूर", "जरूर"}
NO_WORDS = {"no", "nope", "don't", "dont", "do not", "don't do it", "deny", "denied", "cancel", "no thanks",
            "no don't", "never mind", "nevermind", "stop",
            "కాదు", "వద్దు", "లేదు", "వద్దు వద్దు", "ఆపు", "క్యాన్సిల్", "नहीं", "मत करो", "रहने दो", "कैंसल"}
_NEGATIVE = {"no", "nope", "not"}
_NOT_AFTER_OK = {"thanks", "thank", "you", "jarvis"}
# Words that say yes. After a no they make the reply mixed ("no, go ahead", "never mind, send it"), unless the
# reply also negates them ("no, don't send it").
_YES_AFTER_NO = {"sure", "ok", "okay", "yes", "yeah", "allow", "confirm", "go", "ahead", "send", "proceed", "do"}
_NEGATORS = {"don't", "dont", "not"}
_GO_ON = {"go", "ahead", "do", "send", "proceed", "allow", "confirm", "yes", "yeah"}   # an ok that says to go on
_EMPHASIS = {"of", "course", "for", "absolutely", "definitely", "fine", "alright", "great", "please", "sir",
             "i", "i'm", "im", "am", "do", "let's", "lets", "why-not",      # "yes, I'm sure", "sure, why not"
             "thing", "that's", "thats", "సర్", "सर",                     # "sure thing", "హాన్ సర్", "हाँ सर"
             "the", "email", "mail", "message", "reply", "draft", "said",
             "sounds", "good", "correct", "works", "perfect", "cool"}       # "okay sounds good", "yeah that works"    # "yes, I said yes"        # "yes, send the email": what was asked


def _tokens_of(phrases: set) -> set:
    return {w for p in phrases for w in p.split()}
# Words that may follow a yes or no without making it a new request: "yes, go ahead please", "no thanks, not now".
ANSWER_FILLER = {"please", "thanks", "thank", "you", "sir", "jarvis", "go", "ahead", "do", "it", "send", "now", "not",
                 "right", "away", "that", "sure", "ok", "okay", "yes", "yeah", "no", "nope", "allow", "confirm",
                 "and"}                         # "yes, go ahead and do it"


def answer_word(text: str) -> str:
    """A reply as the yes/no lists spell it: lower case, no punctuation, single spaces."""
    from . import textnorm
    text = text.replace("\u2019", "'").replace("\u2018", "'").replace("\u200d", "").replace("\u200c", "")
    return textnorm.clean(text, "'")                # speech often types "don’t" with a curly apostrophe


def answer_of(text: str) -> Optional[bool]:
    """True/False when a reply answers a question ("yes", "yes, go ahead", "no thanks, not now"), else None.
    A yes or no followed by anything else ("ok open safari", "stop everything", "do it later") is a request, not
    an answer, and must reach the brain."""
    c = answer_word(text)
    # "absolutely not", "of course not": a no, read as one ("absolutely not, go ahead" is still mixed)
    c = re.sub(r"^(?:absolutely|definitely|certainly|of course) not\b", "no", c)
    for words, value in ((YES_WORDS, True), (NO_WORDS, False)):
        # "why not" is one phrase after a yes: its "not" is no negative ("sure, why not")
        said = f" {c} ".replace(" why not ", " why-not ").strip() if value else c
        if c in words:
            return value
        # After a yes: filler, emphasis ("of course", "go for it") and the words of any yes phrase ("సరే పంపు",
        # "हाँ भेज दो"), but never a negative ("ok, no thanks" is not a yes). After a no: filler and no words.
        filler = (ANSWER_FILLER | _EMPHASIS | _tokens_of(YES_WORDS)) - _NEGATIVE if value else \
            ANSWER_FILLER | _tokens_of(NO_WORDS)
        for x in words:
            # "ok thanks" closes a chat and "ok jarvis" calls him: only a real yes or no may be followed by them,
            # or an ok that also says to go on ("ok go ahead jarvis")
            rest = said[len(x):].split()
            allowed = filler - _NOT_AFTER_OK if x in ("ok", "okay", "sure") and not _GO_ON & set(rest) else filler
            if said.startswith(x + " ") and all(w in allowed for w in rest):
                if not value and _YES_AFTER_NO & set(rest) and not _NEGATORS & set(said.split()):
                    return None                 # "no, go ahead": both at once is no clear answer
                return value
    return None

ASK_AGAIN = "Sorry, sir, was that a yes or a no?"


def unclear_answer(text: str) -> bool:
    """A reply made only of answer words that is still not a clear yes or no ("ok thanks", "no, go ahead"): the
    question is asked again rather than refused, as a new request would refuse it."""
    if answer_of(text) is not None:
        return False
    c = answer_word(text)
    words = ANSWER_FILLER | _EMPHASIS | _NOT_AFTER_OK | _YES_AFTER_NO | _tokens_of(YES_WORDS) | _tokens_of(NO_WORDS)
    return any(c.startswith(x + " ") and all(w in words for w in c[len(x):].split()) for x in YES_WORDS | NO_WORDS)


def stops_too(text: str) -> bool:
    """A refusal that also says to stop what is running: "stop it", "cancel that" (not a bare "stop" or "cancel",
    which only answer the question)."""
    c = answer_word(text)
    return bool(c) and c not in NO_WORDS and c.split()[0] in ("stop", "cancel", "ఆపు")


Listener = Callable[[dict], None]
CommandHandler = Callable[[str, str], Awaitable[None]]      # (text, source)


class Hub:
    def __init__(self) -> None:
        self.loop: Optional[asyncio.AbstractEventLoop] = None
        self.state: str = "idle"
        self.state_detail: str = ""
        self.listening_paused: bool = False
        self.capabilities: dict[str, bool] = {g: True for g in CAPABILITY_GROUPS}
        self.activity_log: list[dict] = []          # last 200 activity events (for late joiners)
        self.transcript: list[dict] = []            # last 200 final transcript events
        self._listeners: list[Listener] = []
        self._ids = itertools.count(1)
        self._command_handler: Optional[CommandHandler] = None
        self._current: Optional[asyncio.Task] = None
        self._ending: set[asyncio.Task] = set()     # requests cut off but still unwinding: the next one waits for them
        self._pending: dict[str, asyncio.Future] = {}
        self._pending_info: dict[str, dict] = {}
        self._stop_hooks: list[Callable[[], None]] = []
        self.provider_switches: int = 0             # how many times the model was switched (set_provider)
        self.spawn_agent: Optional[Callable[[str], Any]] = None   # set by the brain host: makes a sub-agent
        self.ears: str = "en"                       # "en" = English only, "multi" = Telugu, Hindi and others
        self._ears_handler: Optional[Callable[[str], str]] = None
        self.provider: str = "cloud"                # "cloud" or "local" (Ollama on this Mac)
        self.provider_model: str = ""
        self._provider_handler: Optional[Callable[[str], tuple]] = None
        self.user_speaking: bool = False            # the voice part sets it while he is talking or holds push-to-talk
        self.stop_event = asyncio.Event()           # set while a Stop All is in force
        self.stopped_at = 0.0                       # when the last real Stop came (monotonic clock)
        self.submitted_at = 0.0                     # when he last gave a command of his own (monotonic clock)

    # ---------------------------------------------------------------- setup
    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        """Call once from the main coroutine: hub.bind_loop(asyncio.get_running_loop())"""
        self.loop = loop

    def subscribe(self, fn: Listener) -> Callable[[], None]:
        """fn(event_dict) is called on the hub loop for every event. Returns an unsubscribe fn."""
        self._listeners.append(fn)
        return lambda: self._listeners.remove(fn) if fn in self._listeners else None

    def on_stop(self, fn: Callable[[], None]) -> None:
        """Register a fast, non-blocking hook run on Stop All (e.g. kill speech NOW)."""
        self._stop_hooks.append(fn)

    def set_command_handler(self, fn: CommandHandler) -> None:
        """The brain registers the coroutine that handles one user command."""
        self._command_handler = fn

    def set_provider_handler(self, fn: Callable[[str], tuple], mode: str, model: str) -> None:
        """The brain host registers how to switch between the cloud and the local model."""
        self._provider_handler, self.provider, self.provider_model = fn, mode, model

    def set_ears_handler(self, fn: Callable[[str], str], mode: str) -> None:
        self._ears_handler, self.ears = fn, mode

    def set_ears(self, mode: str) -> str:
        """Which languages the microphone understands: "en" or "multi". Returns a line to say."""
        mode = "multi" if mode == "multi" else "en"
        if self._ears_handler is None:
            return "The voice part is not running, so there are no ears to switch."
        line = self._ears_handler(mode)
        self.activity(line, "info")
        return line

    def ears_changed(self, mode: str) -> None:
        self.ears = mode
        self.emit("ears", mode=mode)

    def set_provider(self, mode: str, ready: Optional[tuple] = None) -> str:
        """Switch the thinking model ("cloud" or "local"). Returns one line to say to the user. ready: the local
        model's readiness, already checked off the event loop (the check blocks)."""
        if self._provider_handler is None:
            return "The model cannot be switched right now."
        before = self.provider
        out = self._provider_handler(mode) if ready is None else self._provider_handler(mode, ready=ready)
        self.provider, self.provider_model, line = out
        if self.provider == mode:      # his choice is in use (a failed switch changed nothing): a slower switch
            self.provider_switches = getattr(self, "provider_switches", 0) + 1   # still checking yields to it
        self.emit("provider", mode=self.provider, model=self.provider_model)
        if self.provider != before:
            self.activity(f"Thinking with the {self.provider} model ({self.provider_model})", "info")
        else:
            self.activity(line, "warn" if mode != before else "info")
        return line

    # ---------------------------------------------------------------- events
    def emit(self, type: str, **data: Any) -> dict:
        ev = {"type": type, **data}
        if type == "activity":
            self.activity_log.append(ev)
            del self.activity_log[:-200]
        elif type == "transcript" and ev.get("final", True):
            self.transcript.append(ev)
            del self.transcript[:-200]
            from . import chatlog                       # keep every finished line for later search
            chatlog.record(str(ev.get("role", "")), str(ev.get("text", "")), str(ev.get("source", "")))
        for fn in list(self._listeners):
            try:
                fn(ev)
            except Exception as e:  # a bad listener must never break the others
                print(f"[hub] listener error: {e!r}")
        return ev

    def emit_threadsafe(self, type: str, **data: Any) -> None:
        if self.loop:
            self.loop.call_soon_threadsafe(lambda: self.emit(type, **data))

    def set_state(self, state: str, detail: str = "") -> None:
        assert state in STATES, state
        self.state, self.state_detail = state, detail
        self.emit("state", state=state, detail=detail)

    def set_state_threadsafe(self, state: str, detail: str = "") -> None:
        if self.loop:
            self.loop.call_soon_threadsafe(self.set_state, state, detail)

    def activity(self, text: str, kind: str = "info", level: Optional[int] = None) -> dict:
        """One line in the dashboard's live feed, e.g. hub.activity('Opened Safari', 'tool', 2)."""
        return self.emit("activity", id=next(self._ids), ts=time.time(), text=text, kind=kind, level=level)

    def activity_threadsafe(self, text: str, kind: str = "info", level: Optional[int] = None) -> None:
        if self.loop:
            self.loop.call_soon_threadsafe(self.activity, text, kind, level)

    def say(self, role: str, text: str, source: str = "typed", final: bool = True) -> None:
        """Add a line to the chat transcript (role: 'user' or 'jarvis')."""
        self.emit("transcript", role=role, text=text, source=source, final=final)

    def snapshot(self) -> dict:
        """Everything a newly opened dashboard needs."""
        return {"state": self.state, "detail": self.state_detail,
                "activity": self.activity_log[-100:], "transcript": self.transcript[-100:],
                "capabilities": dict(self.capabilities),
                "provider": {"mode": self.provider, "model": self.provider_model}, "ears": self.ears, "listening_paused": self.listening_paused, "mic_sleeping": getattr(self, "mic_sleeping", False),
                "permissions": [dict(v) for v in self._pending_info.values()]}

    # ---------------------------------------------------------------- commands
    def submit(self, text: str, source: str = "typed", show: bool = True) -> "asyncio.Future | None":
        """Hand a user command to the brain. A new command cancels the one in progress
        (that is what makes 'Jarvis, <new request>' cut off the current reply). show=False: a request Jarvis makes
        himself (the start-up briefing), run the same way (Stop ends it, it never overlaps another) but not shown
        as something he said. Returns the request's task (None when nothing was started), for a caller that must
        know how it ended."""
        text = (text or "").strip()
        if not text:
            return None
        # A typed/spoken yes or no answers a waiting permission question. It must
        # not go through interrupt(), which would deny the question first.
        if self._pending:
            answer = answer_of(text)
            if answer is not None:
                self.say("user", text, source)
                self.resolve_permission(None, answer)
                if answer is False and stops_too(text):
                    self.interrupt(announce=False)      # "stop it", "cancel that": stop what is running too
                return None
            if unclear_answer(text):
                self.say("user", text, source)
                self.say("jarvis", ASK_AGAIN)
                self.emit("announce", text=ASK_AGAIN)
                return None                             # the question keeps waiting
        if self._command_handler is None:
            return None
        if not show and self._pending:
            return None                     # a request of his own does not start next to a question he is answering
        if show or self.busy:
            # A request of his own cuts in on everything. One Jarvis makes himself (show=False) with nothing running
            # leaves alone what is not a request: speech already playing (a reminder) and questions waiting for
            # his answer (a standing job's), which interrupt() would cut off and count as refused.
            self.interrupt(announce=False)
        # Every request still unwinding, whoever cut it off (this call, or a voice cut-in just before it) and however
        # many there are: they share one Brain, so this one starts only after them.
        old = {t for t in self._ending if not t.done()}
        self.stop_event.clear()
        if show:
            self.submitted_at = time.monotonic()    # the briefing waiting after a cut-in goes by it
            self.say("user", text, source)

        async def _run() -> None:
            try:
                if old:
                    await asyncio.wait(old, timeout=3)
                await self._command_handler(text, source)
            except asyncio.CancelledError:
                me = asyncio.current_task()
                if me is not None:
                    me.cut = True                          # stopped or replaced: for a caller waiting on how it ended
            except Exception as e:
                self.activity(f"Error: {e}", "error")
                me = asyncio.current_task()
                if me is not None:
                    me.error = e                           # failed: for a caller waiting on how it ended
            finally:
                if self._current is asyncio.current_task():
                    self._current = None
                    if self.state != "idle":
                        self.set_state("idle")

        self._current = asyncio.ensure_future(_run())
        return self._current

    def submit_threadsafe(self, text: str, source: str = "voice") -> None:
        if self.loop:
            self.loop.call_soon_threadsafe(self.submit, text, source)

    @property
    def quiet(self) -> bool:
        """Nothing going on that a request Jarvis makes himself should wait for: no request running, nothing being
        said, no question waiting for his answer."""
        return not self.busy and self.state in ("idle", "listening") and not self._pending

    @property
    def busy(self) -> bool:
        return self._current is not None and not self._current.done()

    # ---------------------------------------------------------------- stop / interrupt
    def interrupt(self, announce: bool = True) -> None:
        """Stop speech and the running command immediately. Used by 'Jarvis, stop',
        the Stop button, Option+Space, and by submit() for barge-in."""
        self.stop_event.set()
        for fn in list(self._stop_hooks):
            try:
                fn()
            except Exception as e:
                print(f"[hub] stop hook error: {e!r}")
        if self._current is not None and not self._current.done():
            self._current.cancel()
            self._ending.add(self._current)
            self._current.add_done_callback(self._ending.discard)
        self._current = None
        for pid in list(self._pending):
            self.resolve_permission(pid, False, status="expired")
        if announce:
            self.stopped_at = time.monotonic()      # a real Stop (not a barge-in): the briefing goes by it
            self.emit("stop")
            self.activity("Stopped", "warn")
            self.set_state("idle")

    def interrupt_threadsafe(self, announce: bool = True) -> None:
        if self.loop:
            self.loop.call_soon_threadsafe(self.interrupt, announce)

    # ---------------------------------------------------------------- permission (level 3)
    async def ask_permission(self, summary: str, tool: str = "", timeout: float = 60.0, detail: str = "") -> bool:
        """Block until the user allows or denies. Shown on the dashboard, and the voice
        part may resolve it when the user says 'Jarvis, yes' / 'Jarvis, no'. detail: the complete inputs in readable
        form, for the screens to show with the question when the (spoken, short) summary leaves something out."""
        pid = uuid.uuid4().hex[:8]
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[pid] = fut
        self._pending_info[pid] = {"id": pid, "summary": summary, "tool": tool, "status": "pending",
                                   "detail": detail}
        prev = self.state
        self.set_state("waiting_permission", summary)
        self.activity(f"Waiting for your OK: {summary}", "ask", 3)
        self.emit("permission", id=pid, summary=summary, tool=tool, status="pending", detail=detail)
        try:
            return bool(await asyncio.wait_for(fut, timeout))
        except asyncio.TimeoutError:
            self.resolve_permission(pid, False, status="expired")
            return False
        except asyncio.CancelledError:
            self.resolve_permission(pid, False, status="expired")    # never leave a question hanging
            raise
        finally:
            if self.state == "waiting_permission" and not self._pending:
                # (a second question found the first one's "waiting": with no request running there is nothing to go
                # back to, and "thinking" would never end)
                self.set_state(prev if prev in ("idle", "thinking", "speaking") else
                               "thinking" if self.busy else "idle")

    def resolve_permission(self, pid: Optional[str], allowed: bool, status: Optional[str] = None) -> bool:
        """pid=None resolves the oldest pending request (used by voice 'yes'/'no')."""
        if pid is None:
            pid = next(iter(self._pending), None)
        fut = self._pending.pop(pid, None) if pid else None
        info = self._pending_info.pop(pid, None) if pid else None
        if fut is None:
            return False
        if not fut.done():
            fut.set_result(allowed)
        st = status or ("allowed" if allowed else "denied")
        self.emit("permission", id=pid, summary=(info or {}).get("summary", ""),
                  tool=(info or {}).get("tool", ""), status=st)
        self.activity(("Allowed: " if allowed else "Denied: ") + (info or {}).get("summary", ""), "info", 3)
        return True

    @property
    def has_pending_permission(self) -> bool:
        return bool(self._pending)

    # ---------------------------------------------------------------- toggles
    def set_capability(self, group: str, on: bool) -> None:
        if group in self.capabilities:
            self.capabilities[group] = bool(on)
            self.emit("capabilities", groups=dict(self.capabilities))
            self.activity(f"{group} turned {'on' if on else 'off'}", "info")

    def set_listening_paused(self, paused: bool) -> None:
        self.listening_paused = bool(paused)
        self.emit("listening", paused=self.listening_paused)
        self.activity("Listening paused" if paused else "Listening resumed", "info")


hub = Hub()


_jobs: set = set()


def keep(job):
    """Hold on to a background job until it ends. An asyncio task nobody holds can be thrown
    away half done; this is the one place that holds them."""
    _jobs.add(job)
    job.add_done_callback(_jobs.discard)
    return job
