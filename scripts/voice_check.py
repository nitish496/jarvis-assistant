#!/usr/bin/env python
"""Manual live check of the voice part. Run it in Terminal (which has microphone permission):

    .venv/bin/python scripts/voice_check.py [--seconds 60] [--no-whisper]

No brain, no dashboard. It shows which microphone is in use, a live level / wake-score meter, whether
media is playing, and what WOULD be sent to the brain for everything you say. Try:
  * say "Jarvis, what time is it"          -> would submit "what time is it"
  * say "Jarvis" ... then "open the calculator" -> would submit it (follow-up)
  * play a song or a video                  -> nothing is submitted
  * say something without "Jarvis"          -> ignored
  * hold Option+Space and speak             -> would submit (no wake word needed)
  * "Jarvis, stop" while it speaks (--speak to make it talk) -> interrupt
Ctrl+C to quit.
"""
import argparse
import asyncio
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jarvis.core import Hub                                   # noqa: E402
from jarvis.voice import controller as C                      # noqa: E402
from jarvis.voice.controller import VoiceController           # noqa: E402
from jarvis.voice.tts import Speaker                          # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=0, help="stop after N seconds (default: until Ctrl+C)")
    ap.add_argument("--speak", action="store_true",
                    help="every 'submit' is answered with a long spoken reply so you can test barge-in")
    args = ap.parse_args()

    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    hub = Hub()
    hub.bind_loop(loop)
    speaker = Speaker(hub=hub)

    async def handler(text, source):                          # stands in for the brain
        print(f"\n   >>> WOULD SUBMIT to brain: {text!r}  (source={source})")
        if args.speak:
            speaker.speak("This is a long test answer so that you can interrupt it. " * 4)
    hub.set_command_handler(handler)
    orig = hub.interrupt

    def interrupt(announce=True):
        print("\n   >>> INTERRUPT (stop everything)")
        orig(announce)
    hub.interrupt = interrupt

    vc = VoiceController(hub=hub, speaker=speaker)
    last = {"t": 0.0, "peak": 0.0}

    def on_score(sc, rms, busy):
        last["peak"] = max(last["peak"], sc)
        if time.time() - last["t"] > 0.2:
            bar = "#" * min(40, int(rms / 150))
            print(f"\r  level {rms:7.0f} {bar:<40s} wake {last['peak']:.3f} {'BUSY(media/speaking)' if busy else '                    '}",
                  end="", flush=True)
            last["t"], last["peak"] = time.time(), 0.0
    vc.on_score = on_score
    vc.on_decision = lambda kind, text: print(f"\n   decision: {kind} {text!r}")
    print(f"thresholds: prefilter {C.PREFILTER} (busy {C.PREFILTER_BUSY}), barge-in {C.BARGE_THRESHOLD}")
    vc.start()
    time.sleep(1.5)
    print(f"microphone: {vc.mic.mic_name if vc.mic else '?'} (available={vc.mic.available if vc.mic else False})")
    print("hotkey: Option+Space" + ("" if vc.hotkey and vc.hotkey.listener else " (not active - see log line above)"))
    t0 = time.time()
    try:
        while not args.seconds or time.time() - t0 < args.seconds:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        vc.stop()
        loop.call_soon_threadsafe(loop.stop)
        print("\nstats:", vc.stats)


if __name__ == "__main__":
    main()
