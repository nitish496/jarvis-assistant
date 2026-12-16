"""Live voice mode: one Gemini Live socket carries the whole conversation.

Mic audio goes up as 16 kHz PCM, Gemini's voice comes back as 24 kHz PCM, and Gemini's own voice activity
detection decides when the user stopped and when they cut in. Tool calls from the model run through the
normal tool registry (same safety rules as the rest of Jarvis), and the results go back on the same socket.

This module is only the transport: it does not know about the hub, the menu bar or the glow. The caller
passes in the mic, the speaker, the tool runner and the text callbacks, so tests can drive it with a fake
socket. It is off unless JARVIS_VOICE_MODE=live.
"""
from __future__ import annotations

import asyncio
import os
from typing import Any, AsyncIterator, Awaitable, Callable, Optional

MIC_RATE = 16000            # what the socket takes
SPEAK_RATE = 24000          # what it sends back
DEFAULT_MODEL = os.getenv("JARVIS_LIVE_MODEL", "gemini-3.1-flash-live-preview")

ToolRunner = Callable[[str, dict], Awaitable[str]]
Sink = Callable[[str, str], None]          # (who: "user" | "jarvis", text)


def live_config(system: str, tool_decls: list[dict], voice: str) -> Any:
    from google.genai import types
    return types.LiveConnectConfig(
        response_modalities=["AUDIO"],
        system_instruction=types.Content(parts=[types.Part(text=system)]),
        tools=[{"function_declarations": tool_decls}] if tool_decls else None,
        speech_config=types.SpeechConfig(voice_config=types.VoiceConfig(
            prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice))),
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
    )


def tool_declarations(definitions: list[dict]) -> list[dict]:
    """Registry definitions ({name, description, input_schema}) as Live function declarations."""
    return [{"name": d["name"], "description": d["description"], "parameters_json_schema": d["input_schema"]}
            for d in definitions]


class LiveSession:
    def __init__(self, session: Any, mic: AsyncIterator[bytes], play: Callable[[bytes], None],
                 run_tool: ToolRunner, say: Sink, on_interrupt: Callable[[], None] = lambda: None,
                 on_state: Callable[[str], None] = lambda s: None) -> None:
        self.s = session
        self.mic = mic
        self.play = play
        self.run_tool = run_tool
        self.say = say
        self.on_interrupt = on_interrupt
        self.on_state = on_state
        self.tool_calls = 0
        self._user: list[str] = []
        self._jarvis: list[str] = []
        self._tools: set[asyncio.Task] = set()

    async def _send_mic(self) -> None:
        from google.genai import types
        async for chunk in self.mic:
            await self.s.send_realtime_input(audio=types.Blob(data=chunk, mime_type=f"audio/pcm;rate={MIC_RATE}"))

    async def _answer_tools(self, calls) -> None:
        from google.genai import types
        out = []
        for c in calls:
            self.tool_calls += 1
            try:
                result = await self.run_tool(c.name, dict(c.args or {}))
            except Exception as e:  # noqa: BLE001 - the model must get an answer either way
                result = f"Failed: {type(e).__name__}: {e}"
            out.append(types.FunctionResponse(id=c.id, name=c.name, response={"result": str(result)}))
        await self.s.send_tool_response(function_responses=out)

    def _flush(self, who: str) -> None:
        buf = self._user if who == "user" else self._jarvis
        if buf:
            self.say(who, "".join(buf).strip())
            buf.clear()

    def _start_tools(self, calls) -> None:
        """Tools run beside the call, so a slow one (or one waiting for an OK) never stops the socket being read."""
        t = asyncio.create_task(self._answer_tools(calls))
        self._tools.add(t)
        t.add_done_callback(self._tool_done)

    def _tool_done(self, t: asyncio.Task) -> None:
        self._tools.discard(t)
        if not t.cancelled() and t.exception() is not None:   # e.g. the answer could not be sent: say so, once
            self.say("jarvis", f"(A tool answer was not delivered: {type(t.exception()).__name__})")

    async def _receive(self) -> None:
        # One pass of receive() is one model turn; it ends by itself, so loop to keep listening. A pass that brings
        # nothing means the socket is closed (hang-up, network drop, time limit): then the call is over.
        while True:
            got = 0
            async for msg in self.s.receive():
                got += 1
                if getattr(msg, "go_away", None) is not None:
                    self._flush("user")
                    self._flush("jarvis")
                    return                                  # the server is about to close the session
                sc = getattr(msg, "server_content", None)
                if sc is not None:
                    if getattr(sc, "interrupted", False):
                        self.on_interrupt()
                        self._flush("jarvis")
                        self.on_state("listening")
                    if getattr(sc, "input_transcription", None) and sc.input_transcription.text:
                        self._user.append(sc.input_transcription.text)
                    if getattr(sc, "output_transcription", None) and sc.output_transcription.text:
                        self._jarvis.append(sc.output_transcription.text)
                    mt = getattr(sc, "model_turn", None)
                    for part in (mt.parts if mt and mt.parts else []):
                        blob = getattr(part, "inline_data", None)
                        if blob and blob.data:
                            self.on_state("speaking")
                            self.play(blob.data)
                    if getattr(sc, "turn_complete", False):
                        self._flush("user")
                        self._flush("jarvis")
                        self.on_state("listening")
                tc = getattr(msg, "tool_call", None)
                if tc and tc.function_calls:
                    self.on_state("thinking")
                    self._start_tools(tc.function_calls)
            if not got:
                self._flush("user")
                self._flush("jarvis")
                return

    async def run(self) -> None:
        """Runs until the socket closes, the server says go away, or the mic fails (that error is raised, so the
        call never goes on deaf)."""
        self.on_state("listening")
        sender = asyncio.create_task(self._send_mic())
        receiver = asyncio.create_task(self._receive())
        try:
            done, _ = await asyncio.wait({sender, receiver}, return_when=asyncio.FIRST_COMPLETED)
            if receiver in done:
                receiver.result()
            elif not sender.cancelled() and sender.exception() is not None:
                raise sender.exception()
        finally:
            for t in (sender, receiver):
                t.cancel()
            await asyncio.gather(sender, receiver, return_exceptions=True)
            if self._tools:                                  # let answers already on their way finish
                _, late = await asyncio.wait(set(self._tools), timeout=5)
                for t in late:
                    t.cancel()
                if late:
                    await asyncio.gather(*late, return_exceptions=True)
            self.on_state("closed")


async def connect_and_run(client: Any, config: Any, mic: AsyncIterator[bytes], play: Callable[[bytes], None],
                          run_tool: ToolRunner, say: Sink, model: Optional[str] = None,
                          on_interrupt: Callable[[], None] = lambda: None,
                          on_state: Callable[[str], None] = lambda s: None) -> LiveSession:
    """Open the socket and run the conversation until it ends. Returns the session (for its counters)."""
    async with client.aio.live.connect(model=model or DEFAULT_MODEL, config=config) as s:
        ls = LiveSession(s, mic, play, run_tool, say, on_interrupt, on_state)
        await ls.run()
        return ls
