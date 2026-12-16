"""Questions Jarvis can answer himself in a blink: the time and the date, in English, Telugu and Hindi.
No model call, so the answer is spoken at once (the model path takes 2 to 3 seconds for the same thing)."""
from __future__ import annotations

import datetime as dt
import functools

from jarvis import config, textnorm

_TIME_EN = {"what time is it", "whats the time", "what is the time", "what time is it now", "what is the time now",
            "tell me the time", "time please", "current time", "the time", "what time is it right now", "whats the time now",
            "what's the time", "can you tell me the time", "do you have the time"}
_DATE_EN = {"whats the date", "what is the date", "whats the date today", "what is the date today", "todays date",
            "what is todays date", "whats todays date", "what day is it", "what day is it today", "what day is today",
            "which day is it", "which day is today", "what is today", "whats today", "what date is it"}
_TIME_TE = {"టైమ్ ఎంత", "ఇప్పుడు టైమ్ ఎంత", "టైమ్ ఎంత అయింది", "ఇప్పుడు టైమ్ ఎంత అయింది", "సమయం ఎంత", "ఇప్పుడు సమయం ఎంత",
            "టైమ్ చెప్పు", "ఇప్పుడు టైమ్ చెప్పు", "టైమ్ ఎంత అయ్యింది", "టైం ఎంత", "ఇప్పుడు టైం ఎంత"}
_DATE_TE = {"ఈ రోజు ఏ తేదీ", "ఈరోజు ఏ తేదీ", "ఈ రోజు తేదీ ఎంత", "ఈరోజు తేదీ ఎంత", "ఈ రోజు ఏ రోజు", "ఈరోజు ఏ రోజు", "ఈ రోజు డేట్ ఎంత", "ఈరోజు డేట్ ఎంత"}
_TIME_HI = {"समय क्या है", "टाइम क्या है", "अभी समय क्या है", "अभी टाइम क्या है", "टाइम क्या हुआ है", "कितने बजे हैं", "अभी कितने बजे हैं", "कितना बजा है"}
_DATE_HI = {"आज की तारीख क्या है", "आज कौन सा दिन है", "आज तारीख क्या है", "आज क्या तारीख है", "आज कौन सी तारीख है"}

_BAT_EN = {"battery", "whats the battery", "what is the battery", "how much battery", "how much battery do i have", "how much battery is left",
           "battery level", "whats my battery", "what is my battery", "hows my battery", "how is my battery", "battery percentage",
           "how much charge is left", "battery status", "check the battery", "check my battery"}
_BAT_TE = {"బ్యాటరీ ఎంత ఉంది", "బ్యాటరీ ఎంత", "బ్యాటరీ ఎంత ఉంది ఇప్పుడు", "బ్యాటరీ ఎంత శాతం ఉంది", "ఛార్జింగ్ ఎంత ఉంది", "చార్జింగ్ ఎంత ఉంది"}
_BAT_HI = {"बैटरी कितनी है", "बैटरी कितनी बची है", "बैटरी कितना है", "बैटरी कितने प्रतिशत है", "चार्जिंग कितनी है"}

_TE_DAYS = ["సోమవారం", "మంగళవారం", "బుధవారం", "గురువారం", "శుక్రవారం", "శనివారం", "ఆదివారం"]
_HI_DAYS = ["सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार"]
_TE_MONTHS = ["జనవరి", "ఫిబ్రవరి", "మార్చి", "ఏప్రిల్", "మే", "జూన్", "జూలై", "ఆగస్టు", "సెప్టెంబర్", "అక్టోబర్", "నవంబర్", "డిసెంబర్"]
_HI_MONTHS = ["जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त", "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर"]


def _te_period(h: int) -> str:
    return "రాత్రి" if h < 4 else "ఉదయం" if h < 12 else "మధ్యాహ్నం" if h < 16 else "సాయంత్రం" if h < 19 else "రాత్రి"


def _hi_period(h: int) -> str:
    return "रात" if h < 4 else "सुबह" if h < 12 else "दोपहर" if h < 16 else "शाम" if h < 19 else "रात"


@functools.lru_cache(maxsize=64)
def _normed(phrases: frozenset) -> frozenset:
    """The phrases in the same form as a normalised request, worked out once."""
    return frozenset(textnorm.clean(p, "'").replace("'", "") for p in phrases)


def _kind(text: str) -> tuple[str, str] | None:
    t = textnorm.clean(text, "'").replace("'", "")
    for words, kind, lang in ((_BAT_EN, "battery", "en"), (_BAT_TE, "battery", "te"), (_BAT_HI, "battery", "hi"), (_TIME_EN, "time", "en"), (_DATE_EN, "date", "en"), (_TIME_TE, "time", "te"),
                              (_DATE_TE, "date", "te"), (_TIME_HI, "time", "hi"), (_DATE_HI, "date", "hi")):
        if t in _normed(frozenset(words)):
            return kind, lang
    return None


def battery() -> tuple[float | None, bool]:
    """(percent, plugged in) from this Mac; (None, True) on a desktop without a battery."""
    try:
        import psutil
        b = psutil.sensors_battery()
        return (b.percent, bool(b.power_plugged)) if b else (None, True)
    except Exception:  # noqa: BLE001
        return None, True


def answer(text: str, now: dt.datetime | None = None, bat=None) -> str | None:
    """The spoken answer, or None when this is not a plain time, date or battery question."""
    k = _kind(text)
    if k is None:
        return None
    kind, lang = k
    now = now or dt.datetime.now()
    sir = config.PERSONA_SIR
    if kind == "battery":
        pct, plugged = (bat or battery())
        if pct is None:
            return {"en": "This Mac has no battery", "te": "ఈ మ్యాక్‌కి బ్యాటరీ లేదు", "hi": "इस मैक में बैटरी नहीं है"}[lang] + \
                   {"en": ", sir." if sir else ".", "te": " సర్." if sir else ".", "hi": " सर।" if sir else "।"}[lang]
        p = round(pct)
        if lang == "en":
            out = f"Battery is at {p} percent" + (", charging" if plugged else "")
            return out + (", sir." if sir else ".")
        if lang == "te":
            out = f"బ్యాటరీ {p} శాతం ఉంది" + (", ఛార్జ్ అవుతోంది" if plugged else "")
            return out + (" సర్." if sir else ".")
        out = f"बैटरी {p} प्रतिशत है" + (", चार्ज हो रही है" if plugged else "")
        return out + (" सर।" if sir else "।")
    h12 = now.hour % 12 or 12
    if lang == "en":
        if kind == "time":
            out = f"It is {h12}:{now.minute:02d} {'AM' if now.hour < 12 else 'PM'}"
        else:
            out = f"It is {now:%A}, {now.day} {now:%B}"
        return out + (", sir." if sir else ".")
    if lang == "te":
        if kind == "time":
            out = f"ఇప్పుడు {_te_period(now.hour)} {h12} గంటల {now.minute} నిమిషాలు"
        else:
            out = f"ఈ రోజు {_TE_DAYS[now.weekday()]}, {now.day} {_TE_MONTHS[now.month - 1]}"
        return out + (" సర్." if sir else ".")
    if kind == "time":
        out = f"अभी {_hi_period(now.hour)} के {h12} बजकर {now.minute} मिनट हुए हैं"
    else:
        out = f"आज {_HI_DAYS[now.weekday()]}, {now.day} {_HI_MONTHS[now.month - 1]} है"
    return out + (" सर।" if sir else "।")


# Plain requests that one of Jarvis's own read-only tools answers in full. The tool's text is spoken as it is: no model call.
TOOL_PHRASES = {
    "plan_my_day": {"plan my day", "plan the day", "plan my day please", "what should i do today", "what do i do today",
                    "what is my plan for today", "whats my plan for today", "my plan for today",
                    "ఈ రోజు ప్లాన్ చెప్పు", "నా రోజు ప్లాన్ చెయ్యి", "ఈ రోజు ఏం చేయాలి"},
    "whats_coming": {"what is coming up", "whats coming up", "what is coming up this week", "whats coming up this week",
                     "what do i have this week", "what do i have coming up", "what is coming up soon", "whats on this week",
                     "what is on this week", "what is on my plate", "whats on my plate",
                     "రేపు ఏమి ఉన్నాయి", "ఈ వారం ఏమి ఉన్నాయి", "ఈ వారం ఏం ఉన్నాయి"},
    "list_ideas": {"list my ideas", "list ideas", "show my ideas", "what are my ideas", "read my ideas", "my ideas",
                   "నా ఐడియాలు చెప్పు", "నా ఐడియాస్ చెప్పు"},
    "pick_idea": {"what should i make next", "what should i make", "which idea next", "pick an idea", "pick idea",
                  "what should i work on next", "next idea", "which video next", "what video should i make next",
                  "తర్వాత ఏ వీడియో చేయాలి", "ఏ ఐడియా చేయాలి"},
    "week_recap": {"what did you do this week", "what did you do for me this week", "weekly recap", "week recap",
                   "recap of the week", "recap my week", "what have you done this week", "what did you do for me"},
}


def tool_for(text: str) -> str | None:
    """The name of the tool that answers this plain request by itself, or None."""
    t = textnorm.clean(text, "'").replace("'", "")
    for tool, phrases in TOOL_PHRASES.items():
        if t in _normed(frozenset(phrases)):
            return tool
    return None


import re

_NUM = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
        "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30, "forty five": 45, "forty": 40, "fifty": 50, "sixty": 60}
_N = r"(\d{1,3}|a|an|one|two|three|four|five|six|seven|eight|nine|ten|fifteen|twenty|thirty|forty five|forty|fifty|sixty)"
_UNIT = r"(minutes?|mins?|hours?|hrs?)"
_FOCUS = re.compile(rf"^(?:please )?(?:start |turn on |go into |enable )?(?:focus(?: mode)?|do not disturb|dont disturb me)(?: (?:for|on for) (?:{_N} {_UNIT}|half an hour|half hour))?$")
_FOCUS_OFF = re.compile(r"^(?:please )?(?:turn off|stop|end|disable|cancel) (?:the )?(?:focus(?: mode)?|do not disturb)$|^focus off$")
_SNOOZE = re.compile(rf"^(?:please )?snooze(?: (?:it|that|this|the reminder))?(?: for {_N} {_UNIT})?$")
_POMO = re.compile(r"^(?:please )?(?:start |begin |run )?(?:a |the )?pomodoro(?: timer| round| session)?$")


def _minutes(n: str | None, unit: str | None, half: bool) -> float | None:
    if half:
        return 30
    if not n:
        return None
    v = int(n) if n.isdigit() else _NUM[n]
    return v * 60 if unit.startswith("h") else v


def action_for(text: str) -> tuple[str, dict] | None:
    """(tool, arguments) for a plain command that changes something small and reversible: focus on or off, snooze, pomodoro."""
    t = textnorm.clean(text, "'").replace("'", "")
    if _POMO.match(t):
        return "start_pomodoro", {}
    if _FOCUS_OFF.match(t):
        return "set_focus", {"minutes": 0}
    m = _FOCUS.match(t)
    if m and t.split()[-1] != "please" and ("focus" in t or "disturb" in t):
        mins = _minutes(m.group(1), m.group(2), "half" in t)
        return "set_focus", {"minutes": mins or 60}
    m = _SNOOZE.match(t)
    if m:
        mins = _minutes(m.group(1), m.group(2), False)
        return "snooze_reminder", {"minutes": mins or 10}
    m = _OPEN.match(t)
    if m and m.group(1).strip() and len(m.group(1).split()) <= 4:
        return "open_app", {"name": m.group(1).strip()}     # not an app? the brain then asks the model instead
    m = _WINDOW.match(t)
    if m:
        app = m.group(1).strip()
        where = (m.group(2) or "full").strip().replace("maximise", "maximize")
        if app and app not in ("it", "this", "that", "them", "these", "those") and where in ("left", "right", "top", "bottom", "full", "maximize", "center"):
            return "arrange_windows", {"placements": [{"app": app, "where": where}]}   # no model: direct window move
    m = _WIFI.match(t)
    if m:
        word = m.group(1) or m.group(2) or m.group(3) or ""
        if word in ("on", "off"):
            return "status_item", {"name": "wifi", "action": word}
    return None


_WINDOW = re.compile(r"^(?:please )?(?:put|move|snap|place|set) (?:the )?(.+?) (?:on|to) (?:the )?(left|right|top|bottom|full|maximi[sz]e|center)(?: side| half| of the screen| screen)?(?: please)?$")
_OPEN = re.compile(r"^(?:please )?(?:open|launch|start) (?:the )?(.+?)(?: app)?(?: please)?$")
_WIFI = re.compile(r"^(?:please )?(?:turn |switch )?(on|off)? ?(?:the )?wi ?fi(?: (on|off))?$|^(?:please )?wi ?fi (on|off)$")
