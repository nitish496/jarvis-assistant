"""Run the dashboard with a fake brain (no API key). Usage:
    JARVIS_PORT=8799 .venv/bin/python scripts/demo_dashboard.py
Type anything; include "delete" to see the permission card."""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jarvis import config, server  # noqa: E402
from jarvis.core import hub  # noqa: E402


async def fake_brain(text: str, source: str) -> None:
    hub.set_state("thinking", f"Working on: {text[:50]}")
    await asyncio.sleep(0.8)
    hub.activity(f"Understood request: {text}", "info")
    await asyncio.sleep(0.6)
    hub.activity("Looking up the right tool", "tool", 1)
    await asyncio.sleep(0.6)
    reply = f"You said: {text}."
    if "delete" in text.lower():
        hub.activity("This needs your permission", "warn", 3)
        ok = await hub.ask_permission(f"Delete the file mentioned in: {text}", "delete_file", timeout=60)
        if not ok:
            hub.say("jarvis", "Okay, I did not delete anything.")
            return
        hub.activity("Deleted (demo, nothing really happened)", "tool", 3)
        reply = "Done. The file is deleted."
    hub.set_state("speaking", reply)
    hub.say("jarvis", reply[:12], final=False)
    await asyncio.sleep(0.4)
    hub.say("jarvis", reply)
    await asyncio.sleep(2.0)
    hub.set_state("idle")


async def main() -> None:
    hub.bind_loop(asyncio.get_running_loop())
    hub.set_command_handler(fake_brain)
    runner = await server.start_server()
    hub.activity("Demo dashboard started", "info")
    print(f"Dashboard: {config.DASHBOARD_URL}", flush=True)
    try:
        await asyncio.Event().wait()
    finally:
        await server.stop_server(runner)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
