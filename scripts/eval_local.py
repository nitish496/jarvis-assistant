"""Measure the local model: does it pick the right tool, stay off tools for plain talk, and speak
like Jarvis?  .venv/bin/python scripts/eval_local.py [--plain] [--noroute]   (without the examples / without the talk-or-act check)
No tool is run; only the model's first move is looked at."""
import asyncio, json, re, sys, time
import aiohttp
from jarvis import config
from jarvis.ollama_brain import OllamaBrain, model_name
import jarvis.tools  # noqa

CASES = [  # (what he says, tool expected or None for plain talk)
    ("good morning", None), ("tell me a joke", None), ("what is an api", None),
    ("i think i'll skip breakfast to save time for coding", None), ("who are you", None),
    ("explain how a for loop works in java", None), ("i am bored", None), ("you are pretty smart", None),
    ("is it better to study in the morning or at night", None), ("what is 18 times 12", None),
    ("what's the weather in Delhi", "weather"), ("open spotify", "open_app"), ("play some lofi music", "play_song"),
    ("do i have any unread mail", "check_mail"), ("what's on my calendar tomorrow", "calendar_events"),
    ("remind me to submit the assignment tomorrow at 9 am", "add_reminder"),
    ("send hello to myself on whatsapp", "whatsapp_send"), ("what is the latest ai news", "news"),
    ("set a timer for ten minutes", "set_timer"), ("mute the sound", "set_mute"),
    ("search the web for the price of the m5 macbook air", "search_web"), ("what is on my screen right now", "look_at_screen"),
    ("add buy milk to my tasks", "add_task"), ("what time is it", "get_time"), ("how much battery do i have", "system_stats"),
    ("make a note called ideas saying build a robot", "create_note"), ("pause the music", "pause_music"),
    ("brief me", "daily_briefing"), ("close chrome", "quit_app"), ("remember that my exam is on friday", "remember_fact"),
]


async def one(s, b, text):
    b.history = [{"role": "user", "content": text}]
    t = time.time()
    if "--noroute" not in sys.argv:
        await b._route()
    body = {"model": model_name(), "stream": False, "keep_alive": "30m", "messages": b._messages(),
            "tools": b._tools(), "options": {"num_ctx": config.OLLAMA_CTX, "temperature": 0.3, "seed": 7}}
    async with s.post(config.OLLAMA_URL + "/api/chat", json=body) as r:
        m = (await r.json()).get("message") or {}
    calls = [c["function"]["name"] for c in m.get("tool_calls") or []]
    return calls, (m.get("content") or "").strip(), time.time() - t


async def main():
    b = OllamaBrain(); b.examples = "--plain" not in sys.argv
    right = style = 0; talk = 0; secs = []
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=120)) as s:
        await one(s, b, "hello")                               # load the model before timing
        for text, want in CASES:
            calls, said, dt = await one(s, b, text); secs.append(dt)
            ok = (not calls) if want is None else (calls[:1] == [want])
            right += ok
            note = ""
            if want is None and not calls:
                talk += 1
                good = (len(said.split()) <= 45 and said.lower().count("sir") <= 1 and not re.search(r"[*#`]|^\s*[-\d]+[.)] ", said, re.M)
                        and '{"name"' not in said and bool(said))
                style += good; note = "" if good else "  [style]"
            print(f"{'OK ' if ok else 'BAD'} {dt:4.1f}s  {text[:44]:44} -> {calls or said[:90]!r}{note}")
    print(f"\nright move: {right}/{len(CASES)}   Jarvis manner (of {talk} talk replies): {style}   mean {sum(secs)/len(secs):.1f}s")

asyncio.run(main())
