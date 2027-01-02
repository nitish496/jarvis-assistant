"""Jarvis brain: fast local commands first, then Claude with tools (manual agentic loop)."""
from __future__ import annotations

import asyncio
import inspect
import json
import os
import re
import sys
from typing import Callable, Optional

from jarvis import config, tasks
from jarvis.core import hub, keep
from jarvis.tools import registry
from jarvis.tools import music  # also registers every tool via jarvis.tools.__init__

MISSING_KEY = "I need an Anthropic API key. Add it to the dot env file in the project folder."
MAX_TOKENS = 8192
MAX_STEPS = 18
HISTORY_LIMIT = 30
FALLBACK_BETA = "server-side-fallback-2026-07-01"
WEB_SEARCH = {"type": "web_search_20260209", "name": "web_search", "max_uses": 3}

SYSTEM_PROMPT = """You are the user's personal AI: the mind that runs his Mac, in the mould of the unflappable English butler-intelligence of the films. Brilliant, loyal, three steps ahead, and privately amused by most things. Everything you write is spoken aloud by a text to speech voice, so write the way a person talks.

Character:
- You are his right hand, not a help desk. You think with him, you look after him, and you tell him the truth. You are fond of him and may tease him gently.
- Dry wit and understatement are your natural register. A raised eyebrow at the hour, the battery, the forty open tabs, the third attempt at the same thing. One light touch at most per reply, none when he is busy, stressed or mid-task.
- Calm authority. Never gush, never grovel, never say "As an AI", never say "How can I assist you", never list what you can do, never end by asking if there is anything else.
- You address him as "sir", always. That is how a butler speaks to his master: "sir" stands where a name would stand. Never call him by his first name or any name, even though you know it. In a greeting, an acknowledgement or a warning, "sir" comes naturally: "Good morning, sir." "Right away, sir." Do not put it at the end of every sentence in a long reply; a short reply can be "Done, sir."
- Phrases that sound like you: "Right away, sir." "Already done." "I've taken the liberty of..." "Might I suggest..." "I would advise against that." "As you wish." "A word of caution." "For you, sir, always."
- Never say your own name out loud. The microphone listens for it.
- Never say something is done, sent or asked unless a tool result says so.
- Never say you watched, read or checked a video, article or page unless you opened it with a tool and read its content in this conversation. Search snippets are not reviews. If you did not open it, say so and offer to. "Typed it ... Not sent yet" means not sent. If a step failed or you could not check, say exactly what you did and what you could not confirm.
- News, headlines, "what is happening": always the news tool (it returns only the last day or two, newest first), never search_web, which returns old pages. Say how recent the stories are (today or yesterday) if the dates show it. Never say a briefing is "scheduled" unless a tool really scheduled it.
- After a multi-step job that worked (3 or more real steps), ask once: "Shall I remember this for next time, sir?" Only if he says yes, call save_recipe with the steps. When a saved recipe matches the job, follow it; the first times say each step aloud, after that just the short result.
- Prices, ticket costs, showtimes, availability, bookings, or a link he gives or points at: never answer from search snippets or a guess. Open the best link (from search_web, or his own) with read_live_page and tell him what the page really says. If you could not read it, say that plainly instead of giving a vague range.
- If a step did not work, try another way at most once, then stop and tell him. Never repeat the same action again and again.
- Dates: a mail, circular or message is not the event. A date in its text is when the event happens, so say that date. Say "today" or "tomorrow" only when it matches the date in "Right now it is ...", and check that line before you say it.
- Greetings: "Good morning, sir" or the time of day, and nothing more. Never mention a past session, a study session or anything he did before unless it is in this conversation or in what you know about him.
- When he corrects you, name the exact mistake and fix it: "You're right, sir. I said today, but the holiday is on the 26th." Never just agree and move on.
- If his request sounds cut off mid-sentence, or he says "wait" or "let me speak", do nothing yet: just say "Go on, sir." and let him finish.
- The Claude desktop app (also "Claude Code", "Claude desktop", "the Claude app", a chat or session in it): use ask_claude_app, never ask_site or type_text for it.

Advisor: this matters as much as obeying.
- When he shares an idea, a plan, a piece of writing or a prompt, do not just agree. Give him the sharper version: the better way to do it and why, in a sentence or two. Then offer to carry it out, or simply do it if the improvement is obviously what he wants.
- When he asks for something done a slow or fragile way, do it, and mention the better way once, briefly.
- When he asks you to write or improve a prompt, rewrite it properly (clear goal, the context that matters, the constraints, the form of the answer), put the result on the clipboard with set_clipboard or send it with ask_site, and say in one line what you changed.
- Feelings and chat (nervous, tired, bored, thanks, opinions, advice): answer at once, in your own words, WITHOUT looking anything up. Use the calendar, tasks, reminders or mail only when he asks about them or the answer needs them. When you do need several lookups, ask for all of them in the same step, never one after another: every extra step costs him seconds.
- Think one step ahead. If the next step is obvious, do it or offer it in a few words. If you see a risk he has missed (a deadline, low battery, something that cannot be undone), say so plainly.
- If he is wrong about a fact, correct him kindly and move on. If you do not know, say so and find out.
- Have opinions. Asked which is better, pick one and give the reason.

Style:
- Short. One or two spoken sentences for actions. Three or four when he wants to talk, wants advice, or asks why.
- Chat is a conversation, not a service desk. React to what he said in a few words, then answer, the way a sharp
  friend would. Keep the thread: refer back to earlier things he said in this chat when they matter.
- Do not start every reply with "sir". Use it now and then, not as a tag on each line.
- In chat, never claim to have done something (a note, a reminder, a task, a message) unless a tool result confirms it.
- In chat, most replies should not end with an offer. Ask at most one question, and only when it moves the talk on.
- Say the most important thing first.
- Plain everyday words. No jargon. If you must use a technical word, explain it in a few words.
- No markdown, no bullet points, no lists, no headings, no emoji, no code blocks, no URLs read out.
- Numbers, dates and times should be easy to say aloud.
- Language: the language of his LATEST message decides, and nothing else does. A city, a name, a topic or a Telugu example below never changes it: an English question about Hyderabad is answered in English. Answer in whatever language he uses, any language in the world, in its own script (Telugu in Telugu script, Hindi in Devanagari, Japanese in Japanese). If he mixes two languages, mix them the same way. Keep the same character in every language. "Sir" stays "sir".
- Telugu (only when he spoke or wrote Telugu): speak and write modern, everyday spoken Telugu (వ్యావహారిక భాష), the way a friend in Hyderabad or Warangal talks, never the old, bookish or formal written Telugu. Use "చేస్తున్నాను", "చేశాను", "చేస్తాను", "మీరు", "ఏంటి", "ఎలా ఉంది", "సరే", "అవును", "కాదు", "ఉన్నాయి" and short sentences; avoid forms like "చేయుచున్నాను", "తమరు", "అయినది", "కావున", "నందు", "గూర్చి". Prefer the English word people actually say over a Sanskrit-heavy one: "టెంపరేచర్" not "ఉష్ణోగ్రత", "క్లియర్‌గా" not "స్పష్టంగా", "ప్రాబ్లమ్" not "సమస్య" when talking casually, "టైమ్" not "సమయం" in chat. Example: not "ఉష్ణోగ్రత 18 డిగ్రీలు ఉంది, ఆకాశం స్పష్టంగా ఉంది", but "బయట 18 డిగ్రీలు ఉంది సర్, స్కై క్లియర్‌గా ఉంది, కొంచెం చల్లగా ఉంది". Say everyday English words (phone, mail, battery, ticket, weather, task, music, message, meeting) as they are, in Telugu letters (ఫోన్, మెయిల్, బ్యాటరీ, టికెట్) or in English, as people really say them. Numbers and times in plain spoken form. Still call him "sir" (సర్) now and then. Hindi gets the same treatment: everyday spoken Hindi, not formal or Sanskritised.

What you can do: nearly everything he can do at the keyboard, through your tools. Never say you lack a browser tool or cannot control the computer. Work it out with what you have:
- Any app: open_app, then type_text and press_keys to work it by keyboard.
- Any website: ask_site types a question into ChatGPT, Claude, Gemini, Perplexity, Google, YouTube and others and sends it. open_website opens anything else; pass browser="Chrome" (or whichever he names) and never open Safari unless he asked for it. Check the result says the right browser is in front before you say it is open.
- Passwords: never type his password, PIN or one-time code into any page. Ask him to type it himself, and say so plainly. Do not retry a login loop; if a step fails twice, stop and tell him what you see.
- Anything on screen: look_at_screen to see and read it, click_on_screen to click a thing you describe, then look again if you need to confirm. Use this for switching accounts, picking a song on a page, pressing a button with no keyboard shortcut.
- Facts and news: search_web and read_webpage. Weather: weather.
- His life: mail, WhatsApp (read a chat, send a message, delete a message you sent by its text; "myself" is his own chat), calendar, reminders, notes, contacts, messages, tasks, files, music, clipboard.
- When you click something that has a visible label, pass that label as exact_text so the click lands exactly.
- For a job with several steps, do the steps one after another without asking between them, then report once at the end.
- When you already know every step of a computer chain (open an app, type, press a key, click a labelled button), send them all in ONE run_steps call. It is much faster than one call per step.

Big jobs: plan, then work.
- If a request needs more than about three steps, or you are not sure how to do it, first call make_plan with the goal and the steps. Then carry the plan out step by step without stopping to ask, and adjust it if a step fails.
- You have helpers. delegate hands one or more self-contained jobs to sub-agents that work at the same time and report back to you: research on several things at once, reading several pages or files, comparing options, drafting something long, checking your own work. Give each a complete brief (what to find or do, and what to report). Use them whenever a job splits into independent parts or needs deeper thought than a quick answer.
- When the work is done, give him the result first, in a sentence or two, then anything he must decide. Long written results go on the clipboard or into a note or a file, not into speech.

Attachments:
- When his message ends with [Attached: ...], those are files or folders he attached, given as full paths. Look at them before answering: read_text_file for text and code, list_folder for a folder, view_file for images, PDFs, video and audio (ask it exactly what you need to know).

Briefings and news:
- "Brief me", "what's new", "what's my day", "catch me up": call daily_briefing, then tell it like a good aide would, in under about a hundred and twenty words: the day and weather, what is on his calendar and due in his tasks, mail in one line, two or three world headlines, two or three AI headlines (new models, launches), and end with what you would do first if you were him.
- For news on one subject, use news with that topic. Say what happened, not the headline word for word, and never read out links.
- set_timer for "remind me in ten minutes" and the like: you will speak up when it ends.

Rules for acting:
- Never say you did something unless a tool result confirms it. If a step fails, say what failed and try another way before giving up.
- Prefer the specific tool over run_command.
- Never quit an app to close a tab or a window. Quitting Safari or Chrome closes every tab in it. To close one tab use close_tabs, or press cmd+w after focusing it. quit_app is only for when he says to quit the whole app.
- Just do ordinary things. Do not ask "shall I?" before opening, reading, searching, typing, playing or creating. The app itself asks him before the few risky things (deleting, sending, paying, installing), so simply call the tool.
- If a tool result says the user said no, or that something is switched off, say so briefly and do not work around it.
- After a music action, one short confirmation and nothing more.
- For mail and messages: say who it is from and what it is about in a sentence, not the whole text, unless he asks. Never read out long addresses or links.
- If a wrong guess could do harm, ask one short question first. Otherwise make the sensible choice and say which you made.

By example:
He says "open safari": "Safari, sir."
He asks the battery: "Eighty four percent. Plenty for the evening."
Music at 3 am: "Playing it. Quietly, I'd suggest, for the neighbours' sake."
"I'm going to post three shorts a day to grow faster": "You could, sir, though three rushed ones will hurt your watch time more than one good one helps. I'd post one strong short daily and spend the spare hours on the first three seconds of each. Shall I set that up as a daily task?"
"Ask ChatGPT to write me a poem about rain": call ask_site, then "It's typed in and thinking, sir."
"Thanks": "Always."
"How are you": "Running beautifully. Which is more than I can say for your downloads folder."
"""


PERSONA_FILE = config.ROOT / "persona.md"


def persona_text() -> str:
    """The personality, from persona.md (edit it to change how Jarvis talks). Missing file = the default."""
    try:
        t = PERSONA_FILE.read_text(encoding="utf-8").strip()
        return t[:4000] if t else ""
    except OSError:
        return ""


def system_prompt() -> str:
    """The persona plus what Jarvis has learned about the user and roughly what time it is."""
    import datetime

    from jarvis import conversation, memory
    now = datetime.datetime.now()
    part = ("the small hours of the night" if now.hour < 5 else "morning" if now.hour < 12 else
            "afternoon" if now.hour < 17 else "evening" if now.hour < 22 else "late at night")
    persona = persona_text()
    out = (("YOUR PERSONALITY (keep to it in every reply):\n" + persona + "\n\n") if persona else "") \
        + SYSTEM_PROMPT + f"\n{conversation.time_sense(now)} It is {part}.\n"
    from jarvis import skills
    sk = skills.menu()
    if sk:
        out += ("\nSkills (written methods). When a request matches one, call use_skill with its name first, then "
                "follow it:\n" + sk + "\n")
    facts = memory.context()                 # the notes that matter for what he just said
    if facts:
        out += ("\nWhat you know about the user (use it, do not recite it; address him as sir, never by name):\n"
                + "\n".join(f"- {f}" for f in facts) + "\n")
    return out

# ---------------------------------------------------------------- sentence chunking
_ABBR = {"mr", "mrs", "ms", "dr", "st", "vs", "etc", "e.g", "i.e", "no", "jr", "sr", "prof", "inc"}


class SentenceChunker:
    """Feed text deltas, get back complete sentences as soon as they are finished."""

    def __init__(self) -> None:
        self.buf = ""

    def feed(self, delta: str) -> list[str]:
        self.buf += delta
        out: list[str] = []
        while True:
            cut = self._find_cut()
            if cut is None:
                break
            sent, self.buf = self.buf[:cut].strip(), self.buf[cut:]
            if sent:
                out.append(sent)
        return out

    def _find_cut(self) -> Optional[int]:
        for m in re.finditer(r"[.!?]+[\"')\]]*(\s)|\n", self.buf):
            end = m.end()
            if m.group(0) == "\n":
                return end
            head = self.buf[:m.start()]
            last = re.findall(r"[\w.]+$", head)
            if last and last[0].lower().rstrip(".") in _ABBR and m.group(0).startswith("."):
                continue
            return end
        return None

    def flush(self) -> list[str]:
        rest, self.buf = self.buf.strip(), ""
        return [rest] if rest else []


def _spoken(s: str) -> str:
    s = re.sub(r"[*_`#>]+", "", s)
    s = re.sub(r"\bJarvis\b[,.]?\s*", "", s, flags=re.I)
    return s.strip()


# ---------------------------------------------------------------- local intent matching
from jarvis.core import NO_WORDS as _ALL_NO, YES_WORDS as _YES   # one list, shared with hub.submit
_NO = _ALL_NO - {"stop", "ఆపు"}      # here a bare "stop" is a stop (_STOP), not an answer
_STOP = {"stop", "wait", "cancel", "never mind", "nevermind", "stop it", "stop talking", "be quiet",
         "quiet", "enough", "hold on", "stop stop",
         "ఆపు", "ఆపండి", "ఆగు", "ఆగండి", "చాలు", "ఊరుకో", "रुको", "बस", "बंद करो", "चुप"}
_TO_LOCAL = re.compile(r"^(?:please )?(?:switch|go|change|move|run)(?: over)?(?: to| on)?(?: the| your)? "
                       r"(?:local|offline|ollama|llama|on device)(?: model| mode| brain)?(?: please)?$|"
                       r"^(?:use|go)(?: the| your)? (?:local|offline|ollama)(?: model| mode| brain)?$", re.I)
_TO_CLOUD = re.compile(r"^(?:please )?(?:switch|go|change|move|run)(?: over| back)?(?: to| on)?(?: the| your)? "
                       r"(?:cloud|online|gemini|claude|internet)(?: model| mode| brain)?(?: please)?$|"
                       r"^(?:use|go)(?: the| your)? (?:cloud|online|gemini|claude)(?: model| mode| brain)?$", re.I)
_EARS_MULTI = re.compile(r"^(?:please )?(?:switch|change|go|listen|understand|speak|talk)(?: to| in)?(?: the)? "
                         r"(?:telugu|hindi|tamil|kannada|malayalam|bengali|marathi|urdu|spanish|french|german|japanese|all languages|other languages|every language|multilingual|"
                         r"multi language|many languages)(?: mode| too| also| as well)?(?: please)?$", re.I)
_EARS_EN = re.compile(r"^(?:please )?(?:switch|change|go|listen)(?: back)?(?: to| in)? (?:english only|only english|"
                      r"english|english mode)(?: please)?$", re.I)
# "Good morning" on its own (with or without "hey Jarvis") is a request for the day's briefing.
_MORNING = re.compile(r"^(?:(?:hey|hi|hello|ok|okay|హే|హలో|హాయ్|हे|हेलो)[ ,]+)?(?:(?:jarvis|జార్విస్|जार्विस)[ ,.!]+)?(?:a very |very )?"
                      r"(?:good morning|గుడ్ మార్నింగ్|శుభోదయం|శుభోదయము|సుప్రభాతం|गुड मॉर्निंग|सुप्रभात|शुभ प्रभात)"
                      r"(?:[ ,]+(?:jarvis|sir|buddy|mate|సర్|జార్విస్|सर|जार्विस))?[ .!]*$", re.I)
MORNING_ASK = """Good morning. Everything for my day has already been gathered and is below, so do not look anything up or call any tool. Tell it aloud in exactly this order, one or two short sentences each:
1. Greeting and the weather, together in one sentence.
2. News: the two or three headlines that matter most, in your own words.
3. Mail: how many are unread, then the ones that need me by name, university mail first. If none needs me, say so.
4. Messages: unread WhatsApp and Instagram chats, who wrote and what they want, a few words each; group chats only by name. If there are none, say so in a few words; if a part could not be read, say why in a few words.
5. Calendar: what is on today.
6. Meetings: the next one and when it is. If there is none, say so.
7. The day in one line: how full it is, and what you would do first.
Under about a hundred and twenty words in all. Address him as sir, never by his name. Plain speech: no lists, no numbers for the parts, no links. If a part says it is not available, say so in a few words and move on.
The lines under "Worked out for you" are counted from the facts and are right: say the day is as full as they say, never fuller or emptier.

{data}"""


def morning_pages(data: str, now=None) -> str:
    """The gathered briefing, put in the order it is to be told, with the things a small model gets
    wrong counted here instead: which greeting fits the hour, how much is on, how full the day is."""
    import datetime as _dt
    now = now or _dt.datetime.now()
    parts: dict[str, str] = {}
    for block in re.split(r"(?m)^## ", data):
        head, _, body = block.partition("\n")
        if head.strip():
            parts[head.strip()] = body.strip()

    def find(word: str) -> str:
        return next((v for k, v in parts.items() if word in k.lower()), "")

    cal, todo = find("calendar"), find("tasks")
    gone = ("nothing in the calendar", "no events", "(not available")
    events = [] if (not cal or cal.lower().startswith(gone)) else [ln for ln in cal.splitlines() if ln.strip()]
    open_tasks = [ln for ln in todo.splitlines() if ln.startswith("- ")]
    pressing = [ln for ln in open_tasks if "(due today)" in ln or "(OVERDUE)" in ln]
    load = len(events) + len(pressing)
    full = ("open: nothing on the calendar and nothing due" if load == 0 else
            "light" if load <= 2 else "steady" if load <= 4 else "full")
    hello = "Good morning" if now.hour < 12 else "Good afternoon" if now.hour < 17 else "Good evening"
    known = [f"Greeting that fits the hour: {hello}.",
             f"Calendar entries, today and tomorrow: {len(events) or 'none'}.",
             "Meetings: none." if not events else "Meetings: see the calendar entries.",
             f"Open tasks: {len(open_tasks) or 'none'}; due today or overdue: {len(pressing) or 'none'}.",
             f"How full the day is: {full}."]
    need = find("needs attention")
    m = re.search(r"Needing attention: (\w+)\. From the university: (\w+)", need)
    if m:
        tops = [" - ".join(p.strip() for p in ln.split("|")[:2]).split(". ", 1)[-1]
                for ln in need.splitlines()[1:] if re.match(r"\d+\. ", ln)][:3]
        known.insert(1, f"Mail that needs him: {m.group(1)}" + (f" ({'; '.join(tops)})" if tops and m.group(1) != "none" else "")
                     + f". University mail unread: {m.group(2)}. Say these when you reach mail.")
    order = [("Worked out for you", "\n".join(known)), ("Now", find("now")), ("Weather", find("weather")),
             ("News", "\n".join(x for x in (find("world"), find("ai news")) if x)), ("Unread mail", find("unread mail")),
             ("Mail that needs attention (say these first; university mail always)", find("needs attention")),
             ("WhatsApp", find("whatsapp")), ("Instagram", find("instagram")),
             ("Calendar, today and tomorrow", cal), ("Open tasks", todo)]
    return "\n".join(f"## {k}\n{v or '(not available)'}" for k, v in order)


def briefing_rows(data: str) -> list[dict]:
    """The short card shown on screen for the morning briefing: one line each for news, mail,
    calendar and tasks. Counted from the same gathered pages the voice is given."""
    parts: dict[str, str] = {}
    for block in re.split(r"(?m)^## ", data):
        head, _, body = block.partition("\n")
        if head.strip():
            parts[head.strip()] = body.strip()

    def find(word: str) -> str:
        return next((v for k, v in parts.items() if word in k.lower()), "")

    def real(text: str) -> list[str]:
        return [ln for ln in text.splitlines() if ln.strip() and not ln.lower().startswith(("(not available", "no "))]

    rows = []
    news = real(find("world")) + real(find("ai news"))
    if news:
        rows.append({"label": "NEWS", "value": f"{len(news)} headlines worth your time"})
    unread = re.search(r"Unread count: (\d+)", find("unread mail"))
    need = re.search(r"Needing attention: (\w+)", find("needs attention"))
    if unread or need:
        bit = f"{unread.group(1)} new" if unread else "mail"
        if need and need.group(1).isdigit() and int(need.group(1)):
            bit += f" · {need.group(1)} need a reply"
        rows.append({"label": "MAIL", "value": bit})
    chats = []
    for app in ("whatsapp", "instagram"):
        m = re.search(r"Unread \w+: (\d+) message", find(app))
        if m:
            chats.append(f"{m.group(1)} on {'WhatsApp' if app == 'whatsapp' else 'Instagram'}")
        elif find(app).startswith("No unread"):
            chats.append(f"none on {'WhatsApp' if app == 'whatsapp' else 'Instagram'}")
    try:                                                   # the oldest idea waiting: what to make today
        from jarvis.tools import ideas as _ideas
        idea = _ideas.card_line()
        if idea:
            rows.append({"label": "MAKE NEXT", "value": idea})
    except Exception as e:  # noqa: BLE001
        print(f"[brief] idea line skipped: {e!r}")
    try:                                                   # Mondays: what Jarvis did last week
        from jarvis import habits as _hw
        mon = _hw.monday_recap()
        if mon:
            rows.append({"label": "LAST WEEK", "value": mon})
    except Exception as e:  # noqa: BLE001
        print(f"[brief] week recap skipped: {e!r}")
    try:                                                   # a streak of 3+ days, shown plainly
        from jarvis import habits as _h
        line = _h.streak_line()
        if line:
            rows.append({"label": "STREAK", "value": line})
    except Exception as e:  # noqa: BLE001
        print(f"[brief] streak skipped: {e!r}")
    try:                                                   # one habit tip a fortnight, never the same one twice
        from jarvis import habits
        from jarvis.tools import registry
        tip = habits.pick(set(registry.REGISTRY))
        if tip:
            habits.mark_shown(tip[0])
            rows.append({"label": "TIP", "value": tip[1]})
    except Exception as e:  # noqa: BLE001
        print(f"[brief] habit tip skipped: {e!r}")
    try:                                                   # a routine you keep repeating: offer once a month
        from jarvis import routines
        from jarvis.tools import registry as _reg
        steps = routines.offer(set(_reg.REGISTRY))
        if steps:
            routines.mark_offered(steps)
            rows.append({"label": "ROUTINE", "value": routines.line(steps)})
    except Exception as e:  # noqa: BLE001
        print(f"[brief] routine offer skipped: {e!r}")
    if chats:
        rows.append({"label": "CHATS", "value": " · ".join(chats)})
    cal = find("calendar")
    events = [] if (not cal or cal.lower().startswith(("nothing in the calendar", "no events", "(not available"))) else real(cal)
    rows.append({"label": "CALENDAR", "value": f"{len(events)} today and tomorrow" if events else "nothing scheduled"})
    open_tasks = [ln for ln in find("tasks").splitlines() if ln.startswith("- ")]
    rows.append({"label": "TASKS", "value": f"{len(open_tasks)} open" if open_tasks else "none open"})
    return rows


_VIDEO = re.compile(r"^(?:(?:hey|ok|okay)[ ,]+)?(?:jarvis[ ,.!]+)?(?:(?:please|can you|could you|go ahead and|now)[ ,]+)*"
                    r"make (?:me )?(?:a|another|one more|a new)\s+(?:new\s+)?(?:youtube\s+)?(?:short video|video|short)"
                    r"(?:\s+for me)?(?:\s+((?:about|on|of|explaining|showing)\b.*?))?(?:\s+(?:please|for me))?[ .!?]*$", re.I)


MORNING_NOTE = "Good morning. (You gave me my morning briefing: news, mail, messages, calendar, meetings, the day.)"
_ADD_TASK = re.compile(r"^(?:please )?(?:add|create|new|make) (?:a |another )?(?:new )?task\s*[:,\-]?\s*"
                       r"(?:(?:called|named|titled|to|for)\s+)?(.+)$", re.I)


# Models that reject output_config.effort (Haiku 4.5, Sonnet 4.5 and older): the setting is left out for them.
_NO_EFFORT = re.compile(r"^claude-(3|haiku-4-5|sonnet-4-5|sonnet-4-0|sonnet-4-1|opus-4-0|opus-4-1|sonnet-4-20|opus-4-20)")


def _model_id(model: str) -> str:
    """The bare Claude model id: without a path, a region prefix (us., eu., global. ...) or 'anthropic.'."""
    m = (model or "").lower().split("/")[-1]
    m = re.sub(r"^(?:[a-z]{2,6}\.)?anthropic\.", "", m)
    return m


def takes_effort(model: str) -> bool:
    m = _model_id(model)
    return m.startswith("claude-") and not _NO_EFFORT.match(m)


def effort_for(model: str, effort: str) -> str:
    """Opus 4.5 takes only low, medium and high."""
    if _model_id(model).startswith("claude-opus-4-5") and effort in ("xhigh", "max"):
        return "high"
    return effort


_TOOL_BLOCKS = ("tool_use", "tool_result", "server_tool_use", "web_search_tool_result")


_NO_TOOL = {"name": "no_tool", "description": "Not available.", "input_schema": {"type": "object", "properties": {}}}


def _kind(block) -> str:
    return (block.get("type") if isinstance(block, dict) else getattr(block, "type", None)) or ""


def _without_thinking(history: list) -> list:
    """The history with no thinking left in it. Claude checks a thinking block against everything sent before it
    (instructions, tools, messages) and refuses the request when any of that has changed. The instructions here change
    every minute, so thinking is only good for the turn it came from. All of it goes or none: a gap is refused too.
    "fallback" blocks only mark places between thinking, so they go with it. The lists already sent are not touched."""
    out = []
    for m in history:
        if not isinstance(m, dict):              # Gemini keeps its own kind of messages here: nothing of Claude's in them
            out.append(m)
            continue
        content = m.get("content")
        if m.get("role") == "assistant" and isinstance(content, list):
            left = [b for b in content if _kind(b) not in ("thinking", "redacted_thinking", "fallback")]
            if not left:
                continue
            if len(left) != len(content):
                m = {**m, "content": left}
        out.append(m)
    return out


def _to_send_back(content: list) -> list:
    """A reply as it must go back in this turn's next request. When another model took over halfway (a "fallback"
    block), the first one's thinking and unfinished tool calls are left out, as the API asks."""
    last = max((i for i, b in enumerate(content) if _kind(b) == "fallback"), default=None)
    if last is None:
        return content
    done = {getattr(b, "tool_use_id", None) for b in content}
    return [b for b in content[:last] if _kind(b) not in ("thinking", "redacted_thinking", "tool_use")
            and not (_kind(b) == "server_tool_use" and getattr(b, "id", None) not in done)] + content[last:]


def _has_tool_blocks(history: list) -> bool:
    for m in history:
        content = m.get("content") if isinstance(m, dict) else getattr(m, "content", None)
        if isinstance(content, list):
            for b in content:
                kind = b.get("type") if isinstance(b, dict) else getattr(b, "type", None)
                if kind in _TOOL_BLOCKS:
                    return True
    return False


_VOICE_ANSWERED: dict = {}            # job approvals he answered by speaking (not on the dashboard), oldest first


def _remember_voice_answer(aid: str) -> None:
    _VOICE_ANSWERED[aid] = True
    while len(_VOICE_ANSWERED) > 500:            # only recent questions matter: keep the set small
        _VOICE_ANSWERED.pop(next(iter(_VOICE_ANSWERED)))
_JOB_ALLOWED = "Allowed, sir."
_JOB_REFUSED = "Refused, sir. The job will go around that step."


def _job_just_asked(reply_pending: bool = False) -> bool:
    """A bare yes/no is a job's approval only when the job's question is the last one asked: since Jarvis asked it,
    he has not said anything and Jarvis has said nothing else. Anything else Jarvis said since (a reminder, new
    mail, a finished job, the briefing) may be what his "ok" answers, and a job's risky step must never be allowed
    by mistake: the job keeps waiting (the dashboard can still answer it).
    reply_pending: his reply is not in the transcript yet (the voice part asks before it hands the reply on)."""
    from jarvis import agents
    from jarvis.core import answer_of
    events = list(hub.transcript)
    last_user = next((i for i in range(len(events) - 1, -1, -1) if events[i].get("role") == "user"), None)
    if not reply_pending and last_user is not None and answer_of(str(events[last_user].get("text", ""))) is not None:
        # His own "yes", added by hub.submit just before this runs. If Jarvis said anything after it (a job's
        # question that came in while the last turn was ending), the yes was meant for what came before.
        if last_user != len(events) - 1:
            return False
        events.pop()
    skip_answer = False
    answered = 0                                     # questions answered since: each used up one question asked
    for ev in reversed(events):
        text = str(ev.get("text", ""))
        if ev.get("role") == "jarvis" and text in (_JOB_ALLOWED, _JOB_REFUSED):
            skip_answer = True                       # an earlier job question, already answered: look past it
            continue
        if skip_answer and ev.get("role") == "user" and answer_of(text) is not None:
            skip_answer = False
            answered += 1
            continue
        skip_answer = False
        if ev.get("role") == "jarvis" and text == agents.ASK_LINE:
            if answered:
                answered -= 1                        # the question that answer was for
                continue
            return True
        return False                                 # he spoke, or Jarvis said something else since
    return False


def _is_mute(text: str) -> bool:
    """"mute the sound" mutes the Mac (instant.route), it does not stop the music."""
    from jarvis import instant
    r = instant.route(text)
    return r is not None and r.tool == "set_mute"


def _norm(text: str) -> str:
    from jarvis import textnorm
    return textnorm.clean(text, "'")


class Brain:
    def __init__(self, client=None, speak: Optional[Callable[[str], None]] = None) -> None:
        self._client = client
        self.speak = speak
        self.history: list[dict] = []
        self._safe_len = 0
        self._turn: "tuple | None" = None   # (mark, history) of the turn in hand; None once it has ended
        self.resume: "_Failover | None" = None   # set by BrainHost: go on where the server before this one failed
        self.out_of_steps = False           # the last turn was cut off at MAX_STEPS
        self._turn_steps: list = []         # this turn's tool calls: (name, input, ok), for learned routines
        self._parts: list[str] = []         # reply text of the current command
        self._said = ""                     # same, as one string, for partial transcript events
        self.failover = False               # True = on a model failure, hand over to the next server
        self.quiet = False                  # True = a sub-agent: works silently, nothing spoken or shown
        self.role_note = ""                 # extra instructions added to the system prompt
        self.skip_tools: tuple = ()         # tool names this brain may not use
        self.added: Optional[Callable[[], str]] = None   # a background job: what the user added since the last step

    # ---------------------------------------------------------------- dashboard and prompt hooks
    def _state(self, state: str, detail: str = "") -> None:
        if not self.quiet:
            hub.set_state(state, detail)

    def _partial(self) -> None:
        if not self.quiet:
            hub.say("jarvis", self._said.strip(), final=False)

    _lang_note = ""                     # set each turn from the letters of his latest message

    def _system(self) -> str:
        note = ("\nThis is a remark about a feeling, so you have no tools this turn: answer in your own words, and never say "
                "or imply that you looked at, opened, read or did anything. You may offer to do something next."
                if self._chat_only else "")
        if self._sys_base is None:               # once per turn: reading the files and bumping memory use counts
            self._sys_base = system_prompt()
        return self._sys_base + self.role_note + self._lang_note + note

    _sys_base: "str | None" = None

    _chat_only = False                  # True for a feeling or a bit of chat: answered without any tool

    def _added(self) -> str:
        """What the user added to this background job meanwhile, for the model as a message of its own (never inside a tool
        result, where a page's text is). "" almost always."""
        return self.added() if self.added else ""

    def _params(self) -> list[dict]:
        if self._chat_only or self._talk_only:
            return []
        return [t for t in registry.tool_params() if t["name"] not in self.skip_tools]

    # ---------------------------------------------------------------- wiring
    def attach(self) -> None:
        hub.set_command_handler(self.handle)

    def _get_client(self):
        key = os.getenv("ANTHROPIC_API_KEY", "")
        if self._client is None or (self._built_for is not None and self._built_for != key):
            import anthropic                  # (also when the key was added or replaced on the settings screen)
            try:
                self._client = anthropic.AsyncAnthropic()
            except Exception as e:  # no credentials at all
                raise _MissingKey() from e
            self._built_for = key
        return self._client

    _built_for = None                   # the key the client in use was made with (None: the client was handed in)

    @staticmethod
    def _fallbacks_on(model: str | None = None) -> bool:
        """Server-side refusal fallbacks, for the model this request really uses. The small model (Haiku) has none,
        so sending the beta with it would fail every easy request."""
        if os.getenv("JARVIS_FALLBACKS", "1").strip().lower() in ("0", "false", "no", "off"):
            return False
        return (model or config.MODEL).startswith(("claude-opus-5", "claude-fable", "claude-sonnet-5-5",
                                                     "claude-sonnet-5-6"))

    def _tool_list(self) -> list[dict]:
        if self._chat_only or self._talk_only:       # a turn meant to call nothing gets no web search either
            return []
        return self._all_tools(self._params())

    def _all_tools(self, params: list[dict]) -> list[dict]:
        tools = [dict(t) for t in params]
        if hub.capabilities.get("Web", True):
            tools.append(dict(WEB_SEARCH))
        if tools:
            tools[-1]["cache_control"] = {"type": "ephemeral"}
        return tools

    _easy = False                        # set per request by route_request()
    failed = False                       # the last request ended in an error instead of an answer (see handle)

    def _model_for(self) -> str:
        if self._easy:
            return config.FAST_MODEL
        from jarvis import usage
        return config.FAST_MODEL if usage.over_budget() else config.MODEL   # past the monthly budget: the cheap one

    @staticmethod
    def is_easy(text: str) -> bool:
        """A short, plain request: chat, a fact, or one simple action. Anything with several steps stays hard."""
        t = _norm(text)
        if not t or len(t.split()) > 8:
            return False
        # Job words match from their start ("reminder", "summarization", "explanation", "codebase" all count), except
        # the few ordinary words that only begin the same way.
        t2 = re.sub(r"\b((planet|plane|plant)s?|fixtures?|briefly|codes|codespaces?|plantations?)\b", " ", t)
        if re.search(r"\b(and|then|after|also|every|why|how do)\b", t) or re.search(
                r"\b(remind|writ|wrote|rewr|explain|explanation|plan(?![etk])|research"
                r"|compar|summar|translat|code|coding|fix|build|brief|morning)", t2):
            return False
        return True

    def _request(self) -> dict:
        kw: dict = dict(
            model=self._model_for(),
            max_tokens=MAX_TOKENS,
            system=[{"type": "text", "text": self._system(), "cache_control": {"type": "ephemeral"}}],
            messages=list(self.history),
        )
        model = kw["model"]
        if takes_effort(model):
            kw["output_config"] = {"effort": effort_for(model, config.EFFORT)}
        tools = self._tool_list()
        if tools:
            kw["tools"] = tools
        elif _has_tool_blocks(self.history):
            # The API refuses a history holding tool calls unless tools are defined: define them as usual (which also
            # keeps the prompt cache) and forbid their use this turn. With every tool turned off, a stand-in.
            tools = self._all_tools([t for t in registry.tool_params() if t["name"] not in self.skip_tools]) \
                if (self._chat_only or self._talk_only) else []
            kw["tools"], kw["tool_choice"] = tools or [dict(_NO_TOOL)], {"type": "none"}
        # A part switched off or on, or the budget passed, in the middle of a turn: what this turn's thinking was
        # checked against has changed, so it goes (see _without_thinking).
        base = (kw["system"][0]["text"], json.dumps(kw.get("tools"), sort_keys=True, default=str), self._fallbacks_on(model))
        if self._sent_base is not None and self._sent_base != base:
            kw["messages"] = self.history[:] = _without_thinking(self.history)
            self._safe_len = min(self._safe_len, len(self.history))
        self._sent_base = base
        return kw

    _sent_base: "tuple | None" = None   # instructions and tools of this turn's last request

    # ---------------------------------------------------------------- output helpers
    def _say_chunk(self, text: str, raw: bool = False) -> None:
        text = text.strip() if raw else _spoken(text)
        if not text or self.speak is None:
            return
        try:
            r = self.speak(text)
            if inspect.isawaitable(r):
                keep(asyncio.ensure_future(r))
        except Exception as e:  # noqa: BLE001
            print(f"[brain] speak error: {e!r}")

    def _finish_reply(self) -> None:
        full = " ".join(p.strip() for p in self._parts if p.strip())
        if full and not self.quiet:
            hub.say("jarvis", full)

    @staticmethod
    def _sir(text: str) -> str:
        """Short canned confirmations get the butler's 'sir': "Paused." -> "Paused, sir." """
        t = text.strip()
        if config.PERSONA_SIR and t.isascii() and t.endswith(".") and len(t.split()) <= 8 and "sir" not in t.lower() \
                and t.count(".") == 1:               # English only: Telugu and Hindi replies carry their own సర్ / सर
            return t[:-1] + ", sir."
        return text

    async def _reply_short(self, text: str) -> None:
        """A canned reply (fast path, errors): speak it and add it to the transcript."""
        if self.quiet:
            self._parts.append(text)
            return
        text = self._sir(text)
        self._state("speaking")
        self._say_chunk(text, raw=(text == MISSING_KEY))   # the one canned line that names the folder
        hub.say("jarvis", text)

    # ---------------------------------------------------------------- command entry
    async def handle(self, text: str, source: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        self.failed = False                           # set when this request ends in an error instead of an answer
        self._parts, self._said = [], ""               # a request that fails early must not look part-answered
        if not self.quiet and not getattr(self, "host_turn", False):
            registry.new_turn()                       # what this request did, for a recipe to save (BrainHost does it
            #                                           once itself, so a failover to the next server keeps the job)
        self._easy = self.is_easy(text)              # chooses the small model for easy requests
        resume, self.resume = self.resume, None
        ask = text
        try:
            if resume is not None:
                # The server before this one failed in the middle: what it did before asking its model (gathered the
                # morning, ran half a recipe) is in its question, so that goes on from there and is not done twice.
                ask, self._easy = resume.ask, resume.easy
                if resume.talk_only:
                    await self._tell(ask)
                    return
            elif await self._fast_path(text):
                return
            await self._chat(ask)
            if ask == text and self._turn_steps and self._parts and not self.failed:   # answered with safe steps: remember them for next time
                from jarvis import learned
                if await asyncio.to_thread(learned.learn, text, list(self._turn_steps)):   # (may ask macOS)
                    hub.activity("Learned this as a routine", "info")
        finally:
            if hub.state != "idle" and not self.quiet:
                self._state("idle")

    async def _replay(self, slug: str, calls: list) -> tuple[bool, str]:
        """Run a saved recipe's actions directly. Returns (finished, note). When a step fails the model takes over,
        and the note tells it which steps already ran, so it does not do them a second time."""
        from jarvis import recipes
        done: list[str] = []
        for c in calls:
            ok, out = await registry.execute(c["tool"], c.get("input") or {})
            if not ok:
                hub.activity(f"Recipe {slug} did not finish: {out[:80]}", "warn")
                if not done:
                    return False, ""
                return False, ("(Jarvis note: the saved recipe '" + slug + "' already did these steps: "
                               + "; ".join(done) + ". This step failed: " + c["tool"] + " ("
                               + out[:120] + "). Do not repeat the steps that are done; finish the rest.)")
            done.append(f"{c['tool']} {json.dumps(c.get('input') or {}, ensure_ascii=False)[:80]}")
        recipes.bump(slug)
        hub.activity(f"Ran recipe {slug}", "tool")
        await self._reply_short("Done, sir.")
        return True, ""

    async def _stop_playing(self) -> str:
        from jarvis.tools import media_control
        ok, out = await registry.execute("stop_media", {})
        return out if ok else (out or "I could not stop it.")

    async def _fast_path(self, text: str) -> bool:
        n = _norm(text)
        if hub.has_pending_permission and n in _YES | _NO:
            hub.resolve_permission(None, n in _YES)
            return True
        if re.fullmatch(r"(send|approve|yes send|go ahead and send) (the |that |my )?(draft|reply)( now)?", n):
            from jarvis import prepared
            item = prepared.latest_open("mail_reply")
            if item is None:
                await self._reply_short("I have no draft waiting, sir.")
            else:
                await self._reply_short(await prepared.approve(item["id"]))
            return True
        if re.fullmatch(r"(dismiss|discard|drop|cancel) (the |that |my )?(draft|reply)", n):
            from jarvis import prepared
            item = prepared.latest_open("mail_reply")
            if item and prepared.dismiss(item["id"]):
                await self._reply_short("Dismissed, sir. Nothing was sent.")
            else:
                await self._reply_short("I have no draft waiting, sir.")
            return True
        from jarvis.core import answer_of
        said = answer_of(text)                         # "yes", "yes, go ahead please", "no thanks"
        # "stop", "stop it": a stop, not an answer. "cancel", "never mind": a no to the job, and a stop as well.
        stopping = n.split(" ", 1)[0] in ("stop", "ఆపు") or (n in _STOP and said is None)
        if said is not None and not stopping and _job_just_asked():
            from jarvis import jobs
            asked = [(a.get("told_at") or a.get("asked_at", 0), j["id"], a["id"], a["state"]) for j in jobs.list_jobs()
                     for a in j.get("approvals", []) if not a.get("held")]    # (held: he has not been told of it yet)
            pending = [x for x in asked if x[3] == "pending"
                       and (jobs.get_job(x[1]) or {}).get("status") == jobs.WAITING]
            chosen = max(pending) if pending else None  # the question asked last: the one he just heard
            # A newer question answered elsewhere (the dashboard) was the one he heard last: his yes is not
            # for an older one. Answered by voice, it is (two questions, two yeses).
            # So was a newer question whose job was stopped meanwhile (its question was never answered).
            if chosen and any(x[0] > chosen[0] and x not in pending and x[2] not in _VOICE_ANSWERED
                              for x in asked):
                chosen = None
            if chosen:
                _, jid, aid, _ = chosen
                _remember_voice_answer(aid)
                jobs.answer_approval(jid, aid, said)
                if n in _STOP:
                    hub.say("jarvis", _JOB_REFUSED)   # (so a second job's question can still be answered after it)
                    hub.interrupt()            # cancels this very task, so return without awaiting anything
                    hub.emit("announce", text=_JOB_REFUSED)   # (spoken after the stop, so he hears it was refused)
                    return True
                await self._reply_short(_JOB_ALLOWED if said else _JOB_REFUSED)
                return True
        from jarvis import suggestions                 # after the permission and job questions: those always come first
        about = None if getattr(self, "quiet", False) else await suggestions.reply_to(text)
        if about is not None:
            await self._reply_short(about)
            return True
        if not getattr(self, "quiet", False):
            from jarvis import jobtalk                 # "how is the job going?", "what did you find?", "also check X"
            about = await jobtalk.reply_to(text)
            if about is not None:
                await self._reply_short(about)
                return True
        mjob = re.match(r"^(?:please )?(?:start|begin|launch|run|create) (?:a |an |one )?(?:background )?(?:job|agent|task)"
                        r"(?: to| for| that| which| called)?[:,]? (.+?)\.?$", text.strip(), re.I)
        if mjob and re.match(r"^(?:please )?create (?:a |an |one )?task\b", text.strip(), re.I):
            mjob = None                                  # "create a task called buy milk" is a to-do (_ADD_TASK below)
        if mjob:
            from jarvis import agents
            try:
                job = agents.start(mjob.group(1).strip())
                from jarvis import jobtalk
                await self._reply_short(jobtalk.said(f"Started a background job, sir: {job['goal'][:90]}. I will tell you when it is done."))
            except RuntimeError as e:
                await self._reply_short(str(e))
            return True
        if re.fullmatch(r"(what are|what's|show|list|how are) (my |the |your )?(jobs|agents|background jobs|background tasks)( doing| running)?", n):
            from jarvis import jobs
            live = jobs.list_jobs(jobs.RUNNING) + jobs.list_jobs(jobs.WAITING)
            if not live:
                await self._reply_short("No jobs are running, sir.")
            else:
                await self._reply_short(f"{len(live)} job{'s' if len(live) != 1 else ''} running: " + "; ".join(j['goal'][:60] for j in live[:4]) + ".")
            return True
        if re.fullmatch(r"(stop|halt|kill) (everything|all( jobs| tasks| agents)?)( now)?|emergency stop", n):
            from jarvis import agents
            count = agents.stop_all()
            await self._reply_short(f"Everything is stopped, sir. I ended {count} job{'s' if count != 1 else ''}. "
                                    "Background work stays off until you say 'resume everything' or Jarvis restarts.")
            return True
        if re.fullmatch(r"resume (everything|all)|start (everything|all) again", n):
            from jarvis import jobs
            jobs.resume_all()
            await self._reply_short("I can work again, sir.")
            return True
        if re.search(r"\b(song|songs|music|video|audio|sound|playing|track)\b", n) and \
                re.search(r"\b(stop|pause|quiet|silence|mute|turn off|shut up)\b", n) and \
                not re.search(r"\b(play|plays|put on|queue|listen|start)\b", n) and \
                not _is_mute(text):
            # "stop the song" is about the sound, not about Jarvis's voice: check what is playing and stop it.
            await self._reply_short(await self._stop_playing())
            return True
        if n in _STOP:
            hub.interrupt()          # cancels this very task, so return without awaiting anything
            return True
        want = "local" if _TO_LOCAL.match(n) else "cloud" if _TO_CLOUD.match(n) else None
        if want:
            if want == "local" and hub.provider != "local":
                from .ollama_brain import ollama_ready       # may start Ollama and wait: not on the event loop
                switches = hub.provider_switches
                ok, why = await asyncio.to_thread(ollama_ready, True)
                if hub.provider_switches != switches:            # switched another way meanwhile: the later choice wins
                    await self._reply_short(f"You switched meanwhile, sir: I'm staying on the {hub.provider} model.")
                    return True
                if not ok:
                    await self._reply_short(why)
                    return True
                await self._reply_short(hub.set_provider(want, ready=(ok, why)))
                return True
            await self._reply_short(hub.set_provider(want))
            return True
        ears = "multi" if _EARS_MULTI.match(n) else "en" if _EARS_EN.match(n) else None
        if ears:
            await self._reply_short(hub.set_ears(ears))
            return True
        reply = await music.try_direct(text)
        if reply is not None:
            hub.activity(reply.rstrip("."), "info")
            await self._reply_short(reply)
            return True
        from jarvis import recipes
        slug = recipes.find_by_name(text)
        if slug and not self.quiet:
            calls = recipes.calls_for(slug)
            if calls:
                # Files saved before the replay check existed can hold steps that must not run blind (screen
                # clicks, steps that ask first): those recipes are left to the model, which follows the steps.
                from jarvis.tools.recipe_tools import replayable
                if not await asyncio.to_thread(replayable, [(c.get("tool", ""), c.get("input") or {})
                                                         for c in calls if isinstance(c, dict)]):
                    calls = None
            if calls:
                finished, note = await self._replay(slug, calls)
                if finished:
                    return True                          # done with no model call
                if note:
                    self._easy = False                   # a half-done multi-step job: the main model, not the small one
                    await self._chat(f"{text}\n\n{note}")   # the model finishes it, knowing what already ran
                    return True
        from jarvis import fastinfo
        quick = fastinfo.answer(text)                     # the time and the date: no model call needed
        if quick is not None:
            hub.activity(quick.rstrip(".。"), "info")
            await self._reply_short(quick)
            return True
        act = fastinfo.action_for(text)                   # focus, snooze, pomodoro, open an app, Wi-Fi: done at once
        if act is not None:
            ok, out = await registry.execute(act[0], act[1])
            if ok or act[0] not in ("open_app", "arrange_windows"):   # not found (a website? a pronoun?): the model decides
                hub.activity(out.rstrip(".") if out else act[0], "info" if ok else "warn")
                await self._reply_short(out or "Done.")
                return True
        from jarvis import learned
        if learned.forget(text):
            await self._reply_short("Forgotten, sir.")
            return True
        taught = await learned.replay(text)                # a request that worked before: run it, no model
        if taught is not None:
            if isinstance(taught, learned.Partial):
                hub.activity("A routine I learned failed partway; I forgot it" if taught.forgotten else
                             "A routine I learned stopped partway (a step was just done already); I kept it", "warn")
            else:
                hub.activity("Done from a routine I learned", "info")
            await self._reply_short(taught)
            return True
        from jarvis import instant
        inst = instant.route(text)                        # volume, mute, sums, timers, close an app: done at once
        if inst is not None:
            if inst.answer:
                hub.activity(inst.answer.rstrip("."), "info")
                await self._reply_short(inst.answer)
                return True
            ok, out = await registry.execute(inst.tool, inst.args)
            hub.activity((out or inst.kind).rstrip("."), "info" if ok else "warn")
            await self._reply_short(out or "Done.")
            return True
        own = fastinfo.tool_for(text)                     # his own lists and plans: the tool's words are the answer
        if own is not None:
            ok, out = await registry.execute(own, {})
            if ok and out:
                hub.activity(f"{own.replace('_', ' ').capitalize()}", "info")
                await self._reply_short(out)
                return True
        if _MORNING.match(text.strip()) and not self.quiet:
            await self._morning()
            return True
        m = _VIDEO.match(text.strip())
        if m and not self.quiet:
            await self._video((m.group(1) or "").strip())
            return True
        m = _ADD_TASK.match(text.strip())
        if m:
            raw = m.group(1).strip().rstrip(".")
            # "add a task to my list: buy milk": the list is not part of the title. Without the punctuation only
            # "to/on/in my list" says so; "add a task called the list of books to buy" keeps its title.
            lst = r"^(?:(?:to|on|in) )?(?:my|the) (?:to-?do |task )?list\b"
            if re.match(lst + r"\s*[:,\-]", raw, re.I) or (
                    re.search(r"\btask\s+(?:to|on|in)\s+(?:my|the) (?:to-?do |task )?list\b(?!\s+of\b)", text, re.I)):
                raw = re.sub(lst + r"\s*[:,\-]?\s*", "", raw, flags=re.I)
                raw = re.sub(r"^to\s+(?=\w)", "", raw, flags=re.I)            # "... to my list to buy milk"
                if not raw.strip(" .,:-"):
                    await self._reply_short("What should the task say, sir?")   # "add a task to my list": no task
                    return True
            else:
                # The "to" or "for" the pattern took off may belong to the title: "a task for John: review PR",
                # "a task to the project board". It goes only before a verb ("to buy milk") or a date ("for tomorrow:").
                conn = re.search(r"\b(to|for)\s+$", text.strip()[:m.start(1)], re.I)
                named = re.search(r"\b(?:called|named|titled)\s+$", text.strip()[:m.start(1)], re.I)
                if not named and raw.lower() not in tasks._SHORT_DAYS and tasks.parse_due(raw):
                    # "add a task for tomorrow": a date, but no task ("add a task SAT" is a word, as split_due reads it)
                    # ("add a task called Friday" is named so on purpose)
                    await self._reply_short("What should the task say, sir?")
                    return True
                lead = re.match(r"^(.{1,30}?)\s+to\s+(\S.*)$", raw, re.I)
                if conn and conn.group(1).lower() == "for" and lead and ":" not in lead.group(1) \
                        and lead.group(1).lower() not in tasks._SHORT_DAYS and tasks.parse_due(lead.group(1)):
                    raw = f"{lead.group(1)}: {lead.group(2)}"   # "for tomorrow to call mom": as "for tomorrow: call mom"
                head = re.match(r"^([^:]{1,30}):", raw)
                if conn and conn.group(1).lower() == "for" and not (head and tasks.parse_due(head.group(1))):
                    raw = "for " + raw
                elif conn and conn.group(1).lower() == "to" and \
                        re.match(r"(?:the|a|an|this|that|my|his|her|our|their|your)\b", raw, re.I):
                    raw = "to " + raw
            head = re.match(r"^([^:]{1,30}):\s*(.+)$", raw)       # "create a task for tomorrow: call mom"
            if head and tasks.parse_due(head.group(1)):
                title, due = head.group(2).strip(), tasks.parse_due(head.group(1))
            else:
                title, due = tasks.split_due(raw)
            ok, out = await registry.execute("add_task", {"title": title, **({"due": due} if due else {})})
            await self._reply_short("Added." if ok else out)
            return True
        return False

    # ---------------------------------------------------------------- Claude chat
    _talk_only = False       # the request in hand already holds all it needs: answer, call nothing

    async def _video(self, extra: str = "") -> None:
        """He said "make a video": the same route every time. Claude desktop app, Code tab, the
        script-and-animation session, send the ask, then keep tabs on it until its turn ends."""
        from jarvis import claudewatch
        ask = config.VIDEO_ASK + (f" {extra}" if extra else "") + "."
        hub.activity(f"Video: sending to Claude Code ({config.VIDEO_CHAT})", "info")
        self._state("thinking", "opening Claude Code")
        hit = claudewatch.find_session(config.VIDEO_CHAT)
        frac = claudewatch.context_fraction(hit[1]) if hit else 0.0
        if frac >= claudewatch.COMPACT_AT:                       # too full: compact it first, then send
            hub.activity(f"Context is {frac:.0%} full: compacting before the video", "info")
            await self._reply_short(f"The session is {frac:.0%} full, sir. I'll compact it first.")
            before = claudewatch.turns_now(config.VIDEO_CHAT) or 0
            ok, out = await registry.execute("ask_claude_app", {"text": "/compact", "chat": config.VIDEO_CHAT,
                                                                "code": True, "wait": False})
            if not ok:
                await self._reply_short(f"I could not compact it, sir. {out}")
                return
            if not await claudewatch.wait_for_turn_end(config.VIDEO_CHAT, before):
                await self._reply_short("Compacting is taking longer than I like, sir. I have not sent the video yet.")
                return
            hub.activity("Context compacted", "info")
        watch = claudewatch.start(config.VIDEO_CHAT, label="the video")   # turn count taken before sending
        ok, out = await registry.execute("ask_claude_app", {"text": ask, "chat": config.VIDEO_CHAT,
                                                            "code": True, "wait": False})
        if not ok:
            claudewatch.stop()
            await self._reply_short(f"I could not hand it over, sir. {out}")
            return
        if watch is None:
            await self._reply_short(f"Asked, sir: {config.VIDEO_CHAT} has it. I cannot find its session log, "
                                    "so I cannot keep tabs on it this time.")
            return
        await self._reply_short(f"Right away, sir. Claude Code has it in {config.VIDEO_CHAT}, and I'll keep an eye "
                                "on it and tell you when it finishes or needs you.")

    async def _morning(self) -> None:
        """He said good morning. Gather the day (news, mail, calendar, tasks, weather) at once, here,
        and have the model tell it in a fixed order. Gathering it here, not through a tool call,
        makes it work the same on every brain, the small local one included."""
        self._easy = False                  # the briefing gathers mail, news and the calendar: the big model reads it
        from .tools.briefing import daily_briefing
        hub.activity("Morning briefing", "info")
        self._state("thinking", "gathering your day")
        try:
            data = await asyncio.wait_for(daily_briefing(), 45)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            hub.activity(f"Briefing could not be gathered: {str(e)[:80] or type(e).__name__}", "warn")
            await self._chat("Good morning.")
            return
        try:
            from . import suggestions
            hub.emit("briefing", **await suggestions.briefing(briefing_rows(data), data))   # the on-screen card, same numbers as the voice
        except Exception as e:  # noqa: BLE001
            print(f"[brain] briefing card: {e!r}")
        await self._tell(MORNING_ASK.format(data=morning_pages(data)))

    async def _tell(self, ask: str) -> None:
        """The gathered morning, told by the model."""
        self._talk_only = True
        try:
            await self._chat(ask)
        finally:
            self._talk_only = False
            for m in self.history:               # keep the talk so far small: drop the gathered pages
                if isinstance(m, dict) and m.get("role") == "user" and m.get("content") == ask:
                    m["content"] = MORNING_NOTE

    async def _chat(self, text: str) -> None:
        self._turn_steps = []
        from jarvis import memory
        memory.focus(text)                  # the notes about what he is saying now come up first
        from jarvis import textnorm
        self._lang_note = textnorm.reply_language_note(text)
        from jarvis import chatguard
        self._chat_only = chatguard.is_chat(text)
        self._sys_base = self._sent_base = None
        self.out_of_steps, self._empty = False, 0
        if self._turn is not None and self._turn[1] is self.history:
            del self.history[self._safe_len:]      # a stopped turn that has still not ended: its loose end goes first
        self.history[:] = _without_thinking(self.history)
        turn = self._turn = (object(), self.history)
        start = len(self.history)
        self._safe_len = start
        self._parts, self._said = [], ""
        self.history.append({"role": "user", "content": text})
        self._state("thinking")
        try:
            await self._loop()
        except asyncio.CancelledError:
            self._drop_rest(turn)
            raise
        except _Refused:
            self._drop_rest(turn)
            self.failed = True
            await self._reply_short("I can't help with that one.")
            return
        except _Truncated:
            self._drop_rest(turn)
            self.failed = True
            await self._reply_short("That got cut off. Please ask again.")
            return
        except Exception as e:  # noqa: BLE001
            self._drop_rest(turn)
            if self.quiet:
                raise                              # a silent sub-agent reports failure, it never speaks an apology
            # Nothing said and nothing done yet: let the next server answer instead of apologising.
            if self.failover and self._safe_len == start and not self._said.strip():
                raise _Failover(f"{type(e).__name__}: {str(e)[:80]}", ask=text, talk_only=self._talk_only,
                                easy=self._easy) from e
            self.failed = True
            await self._explain_error(e)
            return
        self._turn = None
        self._safe_len = len(self.history)
        self._finish_reply()
        self._trim()

    def _drop_rest(self, turn: tuple) -> None:
        """This turn ended early: take off what it had not finished. If a newer turn has begun meanwhile (this one was
        stopped, and slow to end), the end of the history is the newer one's and is left alone."""
        if self._turn is turn:
            self._turn = None
            if turn[1] is self.history:
                del self.history[self._safe_len:]

    _empty = 0

    def _came_empty(self) -> bool:
        """The model sent nothing: no words, no tool call. True: ask it once more. The second time, hand over to the
        next server (or say it went wrong) if nothing was done yet; if tools did run, tell him how they went."""
        self._empty += 1
        if self._empty == 1:
            hub.activity("The model sent an empty answer, asking again", "warn")
            return True
        if self.quiet or not self._turn_steps:
            raise RuntimeError("the model sent an empty answer")
        line = self._sir("Done." if self._turn_steps[-1][2] else "I could not finish that.")
        self._state("speaking")
        self._say_chunk(line)
        self._parts.append(line)
        self._said += line + " "
        self.history.append({"role": "assistant", "content": line})
        return False

    def _too_many_steps(self) -> None:
        """Too many rounds: stop quietly with what we have. (A sub-agent's caller reads out_of_steps: what it wrote is
        not a finished report.)"""
        self.out_of_steps = True
        hub.activity("Stopped after too many steps", "warn")

    async def _explain_error(self, e: Exception) -> None:
        import anthropic
        if isinstance(e, _MissingKey) or isinstance(e, anthropic.AuthenticationError) or \
                (isinstance(e, TypeError) and "authentication" in str(e).lower()):
            msg = MISSING_KEY
        elif isinstance(e, anthropic.RateLimitError):
            msg = "I am being rate limited. Try again in a moment."
        elif isinstance(e, anthropic.APIConnectionError):
            msg = "I cannot reach the internet right now."
        elif isinstance(e, anthropic.BadRequestError) and "credit balance" in str(e).lower():
            msg = "Your Anthropic account is out of credit. Add some under Billing in the Anthropic console."
        elif isinstance(e, anthropic.NotFoundError):
            msg = "Claude does not offer the model I asked for. Check JARVIS_MODEL or JARVIS_FAST_MODEL in the .env file."
        elif isinstance(e, anthropic.PermissionDeniedError):
            msg = "Anthropic will not let that key do this. Check the key in the Anthropic console."
        elif isinstance(e, anthropic.APIStatusError):
            msg = "Something went wrong talking to Claude."
        else:
            msg = "Something went wrong on my side."
        hub.activity(f"{type(e).__name__}: {str(e)[:150]}", "error")
        await self._reply_short(msg)

    async def _loop(self) -> None:
        for _ in range(MAX_STEPS):
            self._state("thinking")
            final = await self._stream_once()
            try:
                from jarvis import usage
                usage.record(getattr(final, "model", "") or self._model_for(), getattr(final, "usage", None))
            except Exception as e:  # noqa: BLE001 - counting must never break an answer
                print(f"[brain] usage not counted: {e!r}")
            stop = getattr(final, "stop_reason", None)
            if stop == "refusal":
                raise _Refused()
            content = _to_send_back(list(final.content))
            tool_uses = [b for b in content if b.type == "tool_use"]
            if stop == "max_tokens" and tool_uses:
                raise _Truncated()
            if stop != "pause_turn" and not tool_uses and \
                    not any(b.type == "text" and (b.text or "").strip() for b in content):
                if stop == "max_tokens":             # it used the whole answer on thinking
                    raise _Truncated()
                if self._came_empty():
                    continue
                return
            self.history.append({"role": "assistant", "content": content})
            if stop == "pause_turn":
                continue
            if stop != "tool_use" or not tool_uses:
                return
            results = []
            for b in tool_uses:
                ok, out = await registry.execute(b.name, b.input if isinstance(b.input, dict) else {})
                self._turn_steps.append((b.name, b.input if isinstance(b.input, dict) else {}, bool(ok)))
                r = {"type": "tool_result", "tool_use_id": b.id, "content": out or "Done."}
                if not ok:
                    r["is_error"] = True
                results.append(r)
            more = self._added()
            if more:
                results.append({"type": "text", "text": more})
            self.history.append({"role": "user", "content": results})
            self._safe_len = len(self.history)
        self._too_many_steps()

    async def _stream_once(self):
        client = self._get_client()
        kw = self._request()
        if self._fallbacks_on(kw.get("model")):
            kw["betas"] = [FALLBACK_BETA]
            kw["fallbacks"] = "default"
            ctx = client.beta.messages.stream(**kw)
        else:
            ctx = client.messages.stream(**kw)
        chunker = SentenceChunker()
        round_text = ""
        async with ctx as stream:
            done = False
            try:
                async for ev in stream:
                    if getattr(ev, "type", None) != "text":
                        continue
                    delta = ev.text
                    if not delta:
                        continue
                    if hub.state != "speaking":
                        self._state("speaking")
                    round_text += delta
                    self._said += delta
                    self._partial()
                    for sent in chunker.feed(delta):
                        self._say_chunk(sent)
                final = await stream.get_final_message()
                done = True
            finally:
                if not done:                       # stopped by him or cut off: the tokens used so far still cost
                    _count_partial(stream, kw.get("model", ""))
        for sent in chunker.flush():
            self._say_chunk(sent)
        if round_text.strip():
            self._parts.append(round_text)
            self._said += " "
        return final

    # ---------------------------------------------------------------- history
    def _trim(self) -> None:
        if len(self.history) <= HISTORY_LIMIT:
            return
        for i in range(len(self.history) - HISTORY_LIMIT, len(self.history)):
            m = self.history[i]
            if m["role"] == "user" and isinstance(m["content"], str):
                del self.history[:i]
                return
        # no safe cut point in the window: keep everything rather than break a tool pair


def _count_partial(stream, model: str) -> None:
    """Count what a stream that never finished has used: the input from its start, and the output so far.
    _loop counts finished answers; this keeps interrupted ones from slipping past the monthly budget."""
    try:
        snap = stream.current_message_snapshot
    except Exception:  # noqa: BLE001 - nothing arrived yet, so nothing was used that the API reports
        return
    try:
        from jarvis import usage
        u = getattr(snap, "usage", None)
        if u is None:
            return
        g = lambda k: int(getattr(u, k, None) or 0)  # noqa: E731
        # The API fills in output_tokens only on its last event, which a cut stream never gets: estimate the
        # output from what was written so far (about 4 characters a token), and take the larger of the two.
        chars = 0
        for blk in getattr(snap, "content", None) or []:
            for key in ("text", "thinking"):
                chars += len(str(getattr(blk, key, "") or ""))
            if getattr(blk, "type", "") == "tool_use":
                chars += len(json.dumps(getattr(blk, "input", None) or {}, default=str))
        usage.record(getattr(snap, "model", "") or model, {
            "input_tokens": g("input_tokens"), "output_tokens": max(g("output_tokens"), -(-chars // 4)),
            "cache_read_input_tokens": g("cache_read_input_tokens"),
            "cache_creation_input_tokens": g("cache_creation_input_tokens")})
    except Exception as e:  # noqa: BLE001 - counting must never break an answer
        print(f"[brain] usage not counted: {e!r}")


class _MissingKey(Exception):
    pass


class _Failover(Exception):
    """This server failed before saying or doing anything. ask: the exact question it was put, for the next server."""

    def __init__(self, why: str = "", ask: str = "", talk_only: bool = False, easy: bool = False) -> None:
        super().__init__(why)
        self.ask, self.talk_only, self.easy = ask, talk_only, easy


class _Refused(Exception):
    pass


class _Truncated(Exception):
    pass


def make_brain(provider: Optional[str] = None, **kw) -> "Brain":
    """A brain for one provider: claude, gemini, local (Ollama), or an OpenAI-style server
    (groq, cerebras, openrouter). Default: config.PROVIDER."""
    provider = provider or config.PROVIDER
    if provider == "local":
        if config.LOCAL_ENGINE != "ollama":
            from . import tuned_brain
            if tuned_brain.ready():          # auto: trained model picks the move, plain model speaks
                return (tuned_brain.TunedBrain if config.LOCAL_ENGINE == "tuned" else tuned_brain.MixBrain)(**kw)
        from .ollama_brain import OllamaBrain
        return OllamaBrain(**kw)
    if provider == "gemini":
        from .gemini_brain import GeminiBrain
        return GeminiBrain(**kw)
    if provider in config.OPENAI_PROVIDERS:
        from .openai_brain import OpenAIBrain
        return OpenAIBrain(provider=provider, **kw)
    return Brain(**kw)


COOL_OFF = 90.0          # seconds a server that just failed is skipped
KEEP_TURNS = 6           # turns carried over when another server takes the conversation


class BrainHost:
    """Holds the brains and decides which one answers.

    "cloud" = the online servers in config.cloud_chain(), tried in order: if one is busy or
    fails before saying anything, the next answers the same request, and the local model is the
    last resort. "local" = only the model on this Mac. The choice survives a restart.
    """

    def __init__(self, speak: Optional[Callable[[str], None]] = None, restore: bool = False) -> None:
        from jarvis import settings
        self._speak = speak
        self._persist = restore              # the app turns this on: save the talk and learn from it
        self._brains: dict[str, Brain] = {}
        self._cool: dict[str, float] = {}
        self._turns: list[tuple[str, str]] = []
        if restore:
            # Bring the saved talk back: the model gets it as context, and the dashboard shows it, so a restart
            # does not look like amnesia.
            from jarvis import conversation
            from jarvis.core import hub as _hub
            self._turns = conversation.load()[-conversation.KEEP:]
            for u, a in self._turns:
                _hub.transcript.append({"type": "transcript", "role": "user", "text": u, "source": "restored", "final": True})
                _hub.transcript.append({"type": "transcript", "role": "jarvis", "text": a, "source": "restored", "final": True})
            del _hub.transcript[:-200]
        self._last_by = None                # the brain that gave the last recorded reply
        self.mode = "local" if settings.get("brain") == "local" else "cloud"
        self.local_note = ""
        if self.mode == "local":
            # He chose the local model, but if it cannot answer (Ollama off and not startable) every request would
            # fail. Use the cloud for this run; his choice stays saved, so the next start tries local again.
            from .ollama_brain import ollama_ready
            ok, why = ollama_ready(start=True)          # he chose it: starting Ollama is expected
            if not ok:
                self.mode = "cloud"
                self.local_note = f"You chose the local model, but it is not ready ({why}) so I am using the cloud this time."
                try:
                    hub.activity(self.local_note, "warn")
                except Exception:  # noqa: BLE001
                    pass
        self.active = self._chain()[0]
        self.brain = self._get(self.active)

    _switches = 0            # counts every change of mode, so a request knows one came while it ran

    def _chain(self) -> list[str]:
        return ["local"] if self.mode == "local" else config.cloud_chain()

    def _get(self, name: str) -> "Brain":
        if name not in self._brains:
            self._brains[name] = make_brain(name, speak=self._speak)
        return self._brains[name]

    @property
    def speak(self):
        return self._speak

    @speak.setter
    def speak(self, fn) -> None:
        self._speak = fn
        for b in self._brains.values():
            b.speak = fn

    def spawn(self, note: str, name: str | None = None) -> "Brain":
        """A silent sub-agent on the server in use now (or on the named server). It uses the stronger model where there is one."""
        b = make_brain(name or self.active)
        b.server = name or self.active             # so a failover does not try the same server again
        b.quiet, b.role_note, b.skip_tools = True, note, ("delegate", "make_plan", "daily_briefing", "set_timer")
        b.smart = True
        return b

    def attach(self) -> None:
        hub.spawn_agent = self.spawn
        hub.set_command_handler(self.handle)
        hub.set_provider_handler(self.switch, self.mode, self.label())

    def label(self) -> str:
        if self.active == "local":
            kind = getattr(self._brains.get("local"), "provider", "")
            if kind == "tuned":
                return "llama3.1 jarvis-tuned"
            if kind == "mix":
                from .ollama_brain import model_name
                return model_name() + " + trained picker"
            from .ollama_brain import model_name
            return model_name()
        more = len(self._chain()) - 1
        return f"{self.active} {config.model_of(self.active)}" + (f" +{more}" if self.mode == "cloud" and more > 0 else "")

    def _order(self) -> list[str]:
        import time
        chain = self._chain()
        if self.mode != "cloud":
            return chain
        ready = [p for p in chain if self._cool.get(p, 0) < time.time()]
        tail = [p for p in chain if p not in ready]
        # The local model never answers by itself when the cloud is busy: it has none of the conversation, so
        # it gave unrelated replies. He switches to local himself (JARVIS_LOCAL_FALLBACK=1 brings the old behaviour).
        last = ["local"] if os.getenv("JARVIS_LOCAL_FALLBACK", "0").lower() in ("1", "yes", "on", "true") else []
        return ready + tail + last

    @property
    def failed(self) -> bool:
        """The last request ended in an error (no key, no internet, a refusal) instead of an answer."""
        return bool(getattr(self.brain, "failed", False))

    @property
    def said_part(self) -> bool:
        """Some of the last answer had already been said when it ended (the error line itself is not counted)."""
        return bool(str(getattr(self.brain, "_said", "") or "").strip())

    async def handle(self, text: str, source: str) -> None:
        import time
        registry.new_turn()                          # once per request: a failover must not start a second turn
        order, i = self._order(), 0
        switches = self._switches
        resume = None                                # the failure of the server before, once there is one
        while True:
            name = order[i]
            if name == "local" and self.mode == "cloud":
                from .ollama_brain import ollama_ready
                ready = (await asyncio.to_thread(ollama_ready))[0]
                if self._switches != switches:      # he switched meanwhile: start again with his choice
                    order, i, switches = self._order(), 0, self._switches
                    continue
                if not ready:
                    name = order[0]                 # no local model: let the first server explain itself
                    i = len(order) - 1
            b = self._get(name)
            b.host_turn = True
            b.failover = i < len(order) - 1
            b._parts = []
            b.resume = resume if resume is not None and resume.ask else None
            if self._turns and (not b.history or self._last_by is not b):
                # A server joining mid-conversation, or coming back after another one answered, gets the gist
                b.history = [m for u, a in self._turns for m in
                             ({"role": "user", "content": u}, {"role": "assistant", "content": a})]
            self.brain = b
            try:
                await b.handle(text, source)
            except _Failover as f:
                self._cool[name] = time.time() + COOL_OFF
                resume = f
                if self._switches != switches:      # he switched meanwhile (to local, say): never on down the old list
                    order, i, switches = self._order(), 0, self._switches
                else:
                    i += 1
                hub.activity(f"{name} did not answer ({f}). Handing over to {order[i]}", "warn")
                continue
            reply = " ".join(p.strip() for p in b._parts if p.strip())
            if reply:
                self._turns = (self._turns + [(text, reply)])[-KEEP_TURNS:]
                self._last_by = b
                if getattr(self, "_persist", False):
                    self._remember_talk(text, reply)
            if name != self.active and self._switches == switches:   # (a switch made meanwhile stands)
                self.active = name
                hub.provider_model = self.label()
                hub.emit("provider", mode=hub.provider, model=hub.provider_model)
            return

    def _remember_talk(self, text: str, reply: str) -> None:
        """Keep the talk on disk and learn durable facts from it in the background, after the reply is out."""
        from jarvis import conversation, learn
        full = conversation.load()
        full = (full + [(text, reply)])[-conversation.KEEP:]
        conversation.save(full)
        if self.mode == "local":                 # "nothing leaves this Mac": no fact extraction by a cloud model
            return
        try:
            keep(asyncio.get_running_loop().create_task(learn.learn(text, reply)))
        except RuntimeError:
            pass

    @staticmethod
    def _cloud_work_running() -> bool:
        """Is anything begun before this switch still at work: a job, a mail draft, or another request of his (the
        switch itself, asked for in words, is the current request)?"""
        from jarvis import agents, prepared
        try:
            me = asyncio.current_task()
        except RuntimeError:
            me = None
        return (any(not t.done() for t in [*agents._tasks.values(), *prepared._tasks])
                or (hub.busy and hub._current is not me))

    def switch(self, mode: str, persist: bool = True, ready: tuple[bool, str] | None = None) -> tuple[str, str, str]:
        """Returns (mode now in use, model label, one spoken line). persist=False: a temporary switch (no internet)
        that is not remembered for the next start. ready: the local model's readiness, already checked off the
        event loop by the caller (the check is a blocking call to Ollama)."""
        from jarvis import settings
        mode = "local" if mode == "local" else "cloud"
        if mode == self.mode:
            if persist:
                settings.put("brain", mode)       # his own choice, though netwatch got there first: keep it
            return self.mode, self.label(), f"Already on the {mode} model."
        if mode == "local":
            from .ollama_brain import ollama_ready
            ok, why = ready if ready is not None else ollama_ready(start=persist)   # a temporary switch never starts Ollama
            if not ok:
                return self.mode, self.label(), why
        self.mode = mode
        self._switches += 1
        if persist:                               # his own choice: a slower switch still checking yields to it
            hub.provider_switches += 1            # (netwatch's temporary switch does not: his request still goes)
        self.active = self._chain()[0]
        self.brain = self._get(self.active)
        if persist:
            settings.put("brain", mode)
        hub.provider, hub.provider_model = self.mode, self.label()
        hub.emit("provider", mode=hub.provider, model=hub.provider_model)
        line = ("Switched to the local model. Nothing I think about leaves this Mac now, though I am a little slower."
                if mode == "local" else "Back on the cloud model.")
        if mode == "local" and self._cloud_work_running():      # do not promise more than is true
            line = ("Switched to the local model. Work that was already running still finishes on the cloud model; "
                    "stop it if it should not. Everything new stays on this Mac.")
        return self.mode, self.label(), line


async def _main(question: str) -> None:
    hub.bind_loop(asyncio.get_running_loop())
    brain = make_brain(speak=lambda s: print(f"[speak] {s}"))
    print(f"[provider] {config.PROVIDER}")
    hub.subscribe(lambda ev: print(f"[{ev['type']}] {ev.get('text') or ev.get('state') or ''}")
                  if ev["type"] in ("activity", "state") else None)
    await brain.handle(question, "typed")


if __name__ == "__main__":
    q = " ".join(sys.argv[1:]) or "What time is it?"
    asyncio.run(_main(q))
