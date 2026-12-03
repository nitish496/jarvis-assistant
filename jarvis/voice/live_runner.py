"""Run live voice mode from the terminal: mic in, Gemini voice out, Jarvis's tools on the call.

    cd ~/Jarvis && .venv/bin/python -m jarvis.voice.live_runner

Ctrl-C ends it. This is the first step toward live mode in the app; it does not change the normal voice
pipeline. Needs a Gemini key (in the keychain or .env) and microphone permission for the terminal.
"""
from __future__ import annotations

import asyncio
import sys

import numpy as np

from jarvis import config
from jarvis.voice import livesession as ls
from jarvis.voice.audio import MicStream, RATE

PERSONA = ("You are Jarvis, a calm, dry-witted butler on the user's Mac. Speak in one to three short sentences, "
           "plain words, no lists or markdown, because you are heard out loud. Use a tool when you need one, and "
           "never say something is done unless a tool result says so. Address the user as sir.")


def _speaker():
    import sounddevice as sd
    out = sd.RawOutputStream(samplerate=ls.SPEAK_RATE, channels=1, dtype="int16")
    out.start()
    return out


async def _mic_chunks(mic: MicStream):
    loop = asyncio.get_running_loop()
    while True:
        frame = await loop.run_in_executor(None, mic.read, 0.2)
        if frame is None:
            continue
        data = frame.astype(np.int16).tobytes() if isinstance(frame, np.ndarray) else bytes(frame)
        yield data


async def main() -> None:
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
    out = _speaker()
    mic = MicStream()
    mic.start()

    def play(pcm: bytes) -> None:
        out.write(pcm)

    def say(who: str, text: str) -> None:
        print(f"{'you' if who == 'user' else 'jarvis'}: {text}", flush=True)

    async def run_tool(name: str, args: dict) -> str:
        ok, text = await registry.execute(name, args)
        return text if ok else f"Could not do that: {text}"

    print("Live voice on. Speak; Ctrl-C to stop.", flush=True)
    try:
        ls_done = await ls.connect_and_run(client, cfg, _mic_chunks(mic), play, run_tool, say,
                                           on_state=lambda s: None)
        print(f"Call ended. Tool calls made: {ls_done.tool_calls}", flush=True)
    finally:
        mic.stop()
        out.stop()
        out.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("Stopped.")
