"""Tools that talk to the phone (notifications and questions). Calls are not made: see jarvis/phone.py."""
from __future__ import annotations

from jarvis import phone
from jarvis.tools.registry import Tool, ToolError, register, schema

S = {"type": "string"}


async def phone_notify(text: str) -> str:
    if not phone.configured():
        raise ToolError("The phone link is not set up yet: run python -m jarvis.phone setup in the Jarvis folder, then restart me.")
    if not await phone.notify(text):
        raise ToolError("I could not reach ntfy. Check the internet.")
    return "Sent to your phone."


async def phone_ask(question: str) -> str:
    if not phone.configured():
        raise ToolError("The phone link is not set up yet.")
    answer = await phone.ask(question)
    return f"He answered on the phone: {answer}" if answer else "No answer from the phone yet."


register(Tool("phone_notify", "Send a short notification to his Android phone (ntfy). Use for things he should see "
              "away from the Mac. Not for calls: calls are not available.", schema({"text": S}, ["text"]),
              "Personal", 1, phone_notify, lambda i: "Notifying the phone"))
register(Tool("phone_ask", "Ask him a question on his phone and wait for his answer (up to 15 minutes).",
              schema({"question": S}, ["question"]), "Personal", 1, phone_ask, lambda i: "Asking on the phone"))
