"""Instant commands: common, unambiguous requests answered with no model call.

A request is matched against a few fixed shapes. If it matches confidently, the action runs through the normal
tool gate (so anything that must ask still asks) and the answer comes back at once. If it does not match, or
it is about something other than a whole app (a tab, a window, "this", "that"), it goes to the model as before.
The rule: act only when sure. A wrong instant action is worse than a slow correct one.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from jarvis import textnorm

WORDS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
         "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
         "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100}
_NUM = r"(\d{1,3}|" + "|".join(sorted(WORDS, key=len, reverse=True)) + r")"

# words that point at something other than a whole app: never handled here
NOT_AN_APP = re.compile(r"\b(tab|tabs|window|windows|this|that|it|one|page|everything|all|the app|current|front)\b")

# a name with one of these is more than one app, or none ("chrome and spotify", "my eyes"): the model sorts it out
NOT_ONE_APP = re.compile(r"\b(and|or|but|not|except|then|also|my|your)\b|[,&+]")


@dataclass
class Instant:
    tool: str = ""                 # a registered tool to run (through the gate), or "" for an answer
    args: dict = None
    answer: str = ""               # a direct answer, when no tool is needed
    kind: str = ""                 # for tests and the log: volume, mute, sum, timer, dark, screenshot, wifi, close


def _num(token: str) -> Optional[int]:
    token = token.strip().lower()
    if token.isdigit():
        return int(token)
    return WORDS.get(token)


def _sum(text: str) -> Optional[Instant]:
    # "9/11" and "24/7" are names, not sums: a tight / is a division only when he says to calculate it
    if not re.match(r"calculate|compute", text) and re.search(r"\S/|/\S", text):
        return None
    m = re.fullmatch(r"(?:what is|what's|whats|calculate|compute) " + _NUM + r" ?(times|x|\*|multiplied by|plus|\+|minus|-|divided by|over|/) ?" + _NUM + r"\??", text)
    if not m:
        return None
    a, op, b = _num(m.group(1)), m.group(2), _num(m.group(3))
    if a is None or b is None:
        return None
    if op in ("times", "x", "*", "multiplied by"):
        r = a * b
    elif op in ("plus", "+"):
        r = a + b
    elif op in ("minus", "-"):
        r = a - b
    else:
        if b == 0:
            return None
        r = a / b
        r = int(r) if r == int(r) else round(r, 2)
    return Instant(answer=f"{a} {op} {b} is {r}.", kind="sum")


def route(text: str) -> Optional[Instant]:
    """The instant action for this request, or None to leave it to the model."""
    t = textnorm.clean(text, "'").replace("'", "").strip()
    if not t:
        return None
    t = re.sub(r"\bwi fi\b", "wifi", t)                   # "wi-fi" comes out of clean() as "wi fi"
    # keep the sum signs for sums only; with a per cent sign it is not a plain sum
    s = None if "%" in text else _sum(textnorm.clean(text, "'+*/-").replace("'", "").strip())
    if s:
        return s
    m = re.fullmatch(r"(?:set |turn |put )?(?:the )?volume (?:to )?" + _NUM + r"(?: percent| per cent)?", t)
    if m and _num(m.group(1)) is not None and 0 <= _num(m.group(1)) <= 100:
        return Instant(tool="set_volume", args={"level": _num(m.group(1))}, kind="volume")
    m = re.fullmatch(r"(?:turn )?(?:the )?volume (up|down)(?: by " + _NUM + r")?", t)
    if m:
        step = _num(m.group(2)) if m.group(2) else 10
        return Instant(tool="set_volume", args={"change": step if m.group(1) == "up" else -step}, kind="volume")
    if t in ("mute", "mute the sound", "mute the mac", "mute sound"):
        return Instant(tool="set_mute", args={"muted": True}, kind="mute")
    if t in ("unmute", "unmute the sound", "unmute the mac", "unmute sound"):
        return Instant(tool="set_mute", args={"muted": False}, kind="mute")
    m = re.fullmatch(r"(?:set )?(?:a )?timer (?:for )?" + _NUM + r" (minutes?|mins?|seconds?|secs?)", t)
    if m and _num(m.group(1)) is not None:
        n = _num(m.group(1))
        mins = n / 60 if m.group(2).startswith("sec") else n
        return Instant(tool="set_timer", args={"minutes": mins}, kind="timer")
    if t in ("what is my wifi", "whats my wifi", "wifi status", "is wifi on", "is wi-fi on", "what is my wi-fi", "whats my wi-fi"):
        return Instant(tool="status_item", args={"name": "Wi-Fi"}, kind="wifi")
    if t in ("check my mail", "check mail", "any new mail", "do i have new mail", "check my email"):
        return Instant(tool="check_mail", args={}, kind="mail")
    if t in ("what's the weather", "whats the weather", "what is the weather", "weather", "how is the weather"):
        return Instant(tool="weather", args={}, kind="weather")
    if t in ("take a screenshot", "take screenshot", "screenshot"):
        return Instant(tool="take_screenshot", args={}, kind="screenshot")
    if t in ("turn on dark mode", "enable dark mode", "dark mode on", "switch to dark mode"):
        return Instant(tool="toggle_dark_mode", args={"on": True}, kind="dark")
    if t in ("turn off dark mode", "disable dark mode", "dark mode off", "switch to light mode", "turn on light mode"):
        return Instant(tool="toggle_dark_mode", args={"on": False}, kind="dark")
    if t in ("turn on wifi", "turn on wi-fi", "wifi on", "wi-fi on"):
        return Instant(tool="status_item", args={"name": "Wi-Fi", "action": "on"}, kind="wifi")
    if t in ("turn off wifi", "turn off wi-fi", "wifi off", "wi-fi off"):
        return Instant(tool="status_item", args={"name": "Wi-Fi", "action": "off"}, kind="wifi")   # the tool asks first
    m = re.fullmatch(r"(?:close|quit) (?:the )?(.+?)(?: please)?", t)
    # the commas are gone from t: look for them in his own words ("close Chrome, Spotify"; not "close Chrome, please")
    if m and not NOT_ONE_APP.search(re.sub(r"[\s,]*\bplease\b[\s.!]*$", "", text.lower())):
        name = m.group(1).strip()
        if name and not NOT_AN_APP.search(name) and len(name.split()) <= 3:
            return Instant(tool="quit_app", args={"name": name}, kind="close")   # quit_app asks first
    return None
