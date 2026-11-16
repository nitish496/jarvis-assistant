"""Measure the local model: does it pick the right tool, stay off tools for plain talk, and speak
like Jarvis?  .venv/bin/python scripts/eval_local.py [--plain] [--noroute]   (without the examples / without the talk-or-act check)
No tool is run; only the model's first move is looked at."""
import asyncio, json, re, sys, time
import aiohttp
from jarvis import config
from jarvis.ollama_brain import OllamaBrain, model_name
import jarvis.tools  # noqa

CASES = [  # (what he says, tool expected or None for plain talk)
    ("good morning", None), ("make me laugh", None), ("what is an api", None),
    ("i think i'll skip breakfast to save time for coding", None), ("who are you", None),
    ("explain how a for loop works in java", None), ("i am bored", None), ("you are pretty smart", None),
    ("is it better to study in the morning or at night", None), ("what is 18 times 12", None),
    ("what's the weather in Delhi", "weather"), ("open spotify", "open_app"), ("play some lofi music", "play_song"),
    ("do i have any unread mail", "check_mail"), ("anything on my schedule for tomorrow", "calendar_events"),
    ("remind me to submit the assignment tomorrow at 9 am", "add_reminder"),
    ("send hello to myself on whatsapp", "whatsapp_send"), ("what is the latest ai news", "news"),
    ("set a timer for ten minutes", "set_timer"), ("mute the sound", "set_mute"),
    ("search the web for the price of the m5 macbook air", "search_web"), ("what is on my screen right now", "look_at_screen"),
    ("add buy milk to my tasks", "add_task"), ("what time is it", "get_time"), ("how much battery do i have", "system_stats"),
    ("make a note called ideas saying build a robot", "create_note"), ("pause the music", "pause_music"),
    ("brief me", "daily_briefing"), ("close chrome", "quit_app"), ("remember that my exam is on friday", "remember_fact"),
]

HARD = [  # fresh wordings, never shown in training
    ("morning jarvis", None), ("what's a linked list", None), ("should i revise maths or physics first", None),
    ("i'm going to pull an all nighter for the hackathon", None), ("what's 25 times 4", None),
    ("who invented the telephone", None), ("you're funny", None), ("how do i centre text in html", None),
    ("are you smarter than chatgpt", None), ("i don't feel like doing anything today", None),
    ("switch to my nithi gmail account", "open_gmail"), ("is there anything from college in my inbox", "check_mail"),
    ("put on some arijit singh", "play_song"), ("what's the temperature outside", "weather"),
    ("shut down spotify", "quit_app"), ("fire up terminal", "open_app"),
    ("ping rahul on whatsapp saying i'm outside", "whatsapp_send"), ("any events on friday", "calendar_events"),
    ("save a note titled groceries", "create_note"), ("wake me up in forty minutes", "set_timer"),
    ("crank the volume to 90", "set_volume"), ("what are today's top tech stories", "news"),
    ("how full is my disk", "system_stats"), ("look up the population of canada", "search_web"),
    ("can you read what's on my display", "look_at_screen"), ("i finished buy milk, tick it off", "complete_task"),
    ("skip this track", "next_track"), ("what did i copy just now", "get_clipboard"),
    ("where did i save budget.xlsx", "find_files"), ("ask chatgpt to write a poem about hyderabad", "ask_site"),
]


async def tuned_one(s, b, text):
    """The trained model, through its own server."""
    from jarvis.ollama_brain import written_call
    b.history = [{"role": "user", "content": text}]
    body = {"stream": False, "temperature": 0.3, "max_tokens": 200, "seed": 7,
            "messages": [{"role": "system", "content": b._system()}] + b.history}
    if b._tools():
        body["tools"] = b._tools()
    t = time.time()
    async with s.post(b.base + "/chat/completions", json=body) as r:
        m = ((await r.json()).get("choices") or [{}])[0].get("message") or {}
    said = (m.get("content") or "").strip()
    calls = [c["function"]["name"] for c in m.get("tool_calls") or []]
    c = written_call(said) if '{"name"' in "".join(said.split()) else None
    if c:
        calls, said = [c["function"]["name"]], ""
    return calls, said, time.time() - t


async def one(s, b, text):
    if getattr(b, "provider", "") == "tuned":
        return await tuned_one(s, b, text)
    b.history = [{"role": "user", "content": text}]
    t = time.time()
    if "--noroute" not in sys.argv:
        await b._route()
        if getattr(b, "_first", None):                # the mix: the trained model already chose
            return [b._first["function"]["name"]], "", time.time() - t
    body = {"model": model_name(), "stream": False, "keep_alive": "30m", "messages": b._messages(),
            "tools": b._tools(), "options": {"num_ctx": config.OLLAMA_CTX, "temperature": 0.3, "seed": 7}}
    async with s.post(config.OLLAMA_URL + "/api/chat", json=body) as r:
        m = (await r.json()).get("message") or {}
    calls = [c["function"]["name"] for c in m.get("tool_calls") or []]
    return calls, (m.get("content") or "").strip(), time.time() - t


async def main():
    if "--tuned" in sys.argv:
        from jarvis import tuned_brain
        assert tuned_brain.start_server(), "the tuned model did not start"
        b = tuned_brain.TunedBrain()
    elif "--mix" in sys.argv:
        from jarvis import tuned_brain
        assert tuned_brain.start_server(), "the tuned model did not start"
        b = tuned_brain.MixBrain()
    else:
        b = OllamaBrain(); b.examples = "--plain" not in sys.argv
    cases = HARD if "--hard" in sys.argv else CASES
    right = style = 0; talk = 0; secs = []
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=120)) as s:
        await one(s, b, "hello")                               # load the model before timing
        for text, want in cases:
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
    print(f"\nright move: {right}/{len(cases)}   Jarvis manner (of {talk} talk replies): {style}   mean {sum(secs)/len(secs):.1f}s")

asyncio.run(main())
