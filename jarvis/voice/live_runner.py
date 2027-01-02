"""Run live voice mode from the terminal: mic in, Gemini voice out, Jarvis's tools on the call.

    cd ~/Jarvis && .venv/bin/python -m jarvis.voice.live_runner

Ctrl-C ends it. On the Mac's speakers the mic is muted while Jarvis talks (so he does not hear himself); with
headphones, set JARVIS_LIVE_HEADPHONES=1 to talk over him. This is the first step toward live mode in the app; it does not change the normal voice
pipeline. Needs a Gemini key (in the keychain or .env) and microphone permission for the terminal.
"""
from __future__ import annotations

import asyncio
import os
import queue
import sys
import threading
import time

import numpy as np

from jarvis import config, settings
from jarvis.voice import livesession as ls
from jarvis.voice.audio import MicStream, RATE, close_output, open_output

PERSONA = ("You are Jarvis, a calm, dry-witted butler on the user's Mac. Speak in one to three short sentences, "
           "plain words, no lists or markdown, because you are heard out loud. Use a tool when you need one, and "
           "never say something is done unless a tool result says so. Address the user as sir.")


class Speaker:
    """Plays Gemini's voice on its own thread, so writing audio never blocks the call (the mic keeps going up and
    replies keep coming down). cut() drops what is still queued, for when the user talks over Jarvis."""
    PIECE = ls.SPEAK_RATE * 2 // 50                 # 20 ms of 16-bit mono

    def __init__(self, out, reopen=None) -> None:
        self.out = out
        self.reopen = reopen                        # makes a new output when this one fails (its device went away)
        self.q: queue.Queue = queue.Queue()
        self.gen = 0
        self.last_sound = 0.0
        self._t = threading.Thread(target=self._loop, daemon=True)
        self._t.start()

    def play(self, pcm: bytes) -> None:
        self.q.put((self.gen, pcm))

    def cut(self) -> None:
        self.gen += 1
        while True:
            try:
                self.q.get_nowait()
            except queue.Empty:
                break

    def busy(self) -> bool:
        """True while Jarvis is talking (and a moment after, for the room's echo to die down)."""
        return not self.q.empty() or time.monotonic() - self.last_sound < 0.35

    def _loop(self) -> None:
        while True:
            item = self.q.get()
            if item is None:
                return
            gen, pcm = item
            for i in range(0, len(pcm), self.PIECE):
                if gen != self.gen:
                    break                               # cut in: drop the rest of this reply
                try:
                    self.out.write(pcm[i:i + self.PIECE])
                except Exception as e:  # noqa: BLE001 - this thread must go on: without it the mic stays muted
                    print(f"[live] sound output failed: {e!r}", flush=True)
                    self._new_out()
                    break
                self.last_sound = time.monotonic()

    def _new_out(self) -> None:
        if self.reopen is None:
            return
        close_output(self.out, now=True)
        try:
            self.out = self.reopen()
        except Exception as e:  # noqa: BLE001 - tried again with the next piece of sound
            print(f"[live] no sound output: {e!r}", flush=True)

    def close(self, wait: float = 1.0) -> None:
        """Stop playing and wait for the playback thread, so the output stream is never closed under a write."""
        self.cut()
        self.q.put(None)
        self._t.join(timeout=wait)


def _speaker():
    return open_output(samplerate=ls.SPEAK_RATE, channels=1, dtype="int16")


# On the Mac's own speakers the mic hears Jarvis and Gemini takes it for the user cutting in. So unless the user
# says they wear headphones, the mic is muted while Jarvis talks (like the normal voice pipeline).
HEADPHONES = os.getenv("JARVIS_LIVE_HEADPHONES", "0") == "1"


async def needs_ok_refusal(name: str, args: dict) -> str | None:
    """Live mode cannot show or hear a permission question yet. Instead of waiting 60 seconds in silence for an
    answer that cannot come, a tool that needs the user's OK is refused at once, with a reason the model can say."""
    from jarvis.tools import registry
    if await registry.needs_ok(name, args or {}):         # the same rule as normal Jarvis, learned yeses included
        return ("Could not do that: it needs the user's OK, and live voice cannot ask yet. Tell the user to ask "
                "normal Jarvis for it.")
    return None


async def _mic_chunks(mic: MicStream, muted=lambda: False):
    loop = asyncio.get_running_loop()
    while True:
        frame = await loop.run_in_executor(None, mic.read, 0.2)
        if frame is None or muted():
            continue
        data = frame.astype(np.int16).tobytes() if isinstance(frame, np.ndarray) else bytes(frame)
        yield data


async def main() -> None:
    if settings.get("brain") == "local":
        sys.exit("You chose the local model, and live mode sends your voice to Google. Switch to the cloud model first.")
    from google import genai
    from google.genai import types
    from jarvis.tools import registry
    import jarvis.tools  # noqa: F401  (registers every tool)

    key = (config.keys("gemini") or [""])[0]
    if not key:
        sys.exit("No Gemini key found. Add one in Jarvis settings or .env first.")
    client = genai.Client(api_key=key, http_options=types.HttpOptions(api_version="v1beta"))

    tools = ls.tool_declarations(registry.tool_params())
    cfg = ls.live_config(PERSONA, tools, config.CHARON_VOICE)
    spk = Speaker(_speaker(), _speaker)
    mic = MicStream()
    mic.start()

    def say(who: str, text: str) -> None:
        print(f"{'you' if who == 'user' else 'jarvis'}: {text}", flush=True)

    async def run_tool(name: str, args: dict) -> str:
        refused = await needs_ok_refusal(name, args)
        if refused:
            return refused
        ok, text = await registry.execute(name, args)
        return text if ok else f"Could not do that: {text}"

    print("Live voice on. Speak; Ctrl-C to stop.", flush=True)
    try:
        ls_done = await ls.connect_and_run(client, cfg, _mic_chunks(mic, muted=(lambda: False) if HEADPHONES else spk.busy),
                                           spk.play, run_tool, say, on_interrupt=spk.cut, on_state=lambda s: None)
        print(f"Call ended. Tool calls made: {ls_done.tool_calls}", flush=True)
    finally:
        mic.stop()
        spk.close()
        close_output(spk.out)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("Stopped.")
