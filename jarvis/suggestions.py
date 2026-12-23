"""Suggestions: a few useful offers Jarvis makes by himself, each with one action that a yes does.

Every few minutes he looks, read-only and without any model, at what is already on this Mac: calendar, tasks, reminders
and mail. Small rules (the find_ functions) turn that into offers: time for a deadline, a clash, what goes with the next
class, a reply he owes, something that slipped. No app is started for it. Titles and mail subjects come from other
people: they are shown as text, and the tool a yes runs is always chosen here, never read from them.

Not nagging matters most: each thing is offered once, at most 5 are open and 2 of a kind, at most 2 a day are said aloud,
and a kind he keeps passing on goes quiet by itself. (kind "follow_up" is reserved: no rule finds those yet, see KINDS.)
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import re
import time
import uuid
from pathlib import Path
from urllib.parse import quote

from jarvis import config, names, settings, store, textnorm
from jarvis.core import answer_of, hub as _hub, keep
from jarvis.tools import registry
from jarvis.tools.registry import Tool, ToolError, aq, register, schema

FILE = config.DATA_DIR / "suggestions.json"
EVERY = 300                    # seconds between looks (a class 10 to 30 minutes away is seen at least twice)
MAIL_EVERY = 900               # ... and between questions to the Mail app
MAX_OPEN, PER_KIND = 5, 2
SPOKEN_A_DAY = 2
UNANSWERED = 4                 # so many said aloud in a row without any answer: from then on at most one a day
ANSWER_FOR = 75                # seconds a spoken "yes" counts for what he just heard (saying it takes some of them)
LATER = 3 * 3600
KEEP = 60 * 86400              # how long an answered one is remembered, so it is not offered again
# How each kind learns: "passes" counts how often in a row he said no or let one he could see run out. At QUIET_AFTER
# that kind is no longer said aloud, at SILENT_AFTER no longer offered. One yes sets it back to 0; so does unmuting.
QUIET_AFTER, SILENT_AFTER = 3, 6

# "follow_up" (his own mail nobody answered) has no finder: an answer he archived or got in another account cannot be
# seen cheaply, and "no answer came" would then be untrue.
KINDS = {"deadline": "time for deadlines", "clash": "calendar clashes", "get_ready": "things for the next class or meeting",
         "owed_reply": "replies you owe", "follow_up": "follow-ups", "missed": "things that slipped"}
# The only tools a suggestion may run.
ACTIONS = {"add_calendar_event", "open_app", "add_reminder", "prepare_reply", "open_related"}


# ---------------------------------------------------------------- words and times
def _clean(text, limit: int = 60) -> str:
    """Somebody else's title as one short plain line: no hidden characters, no links."""
    t = registry._UNSEEN.sub(" ", str(text or ""))
    t = " ".join(re.sub(r"\b(?:https?://|www\.)\S+", "(link)", t).split())
    return t if len(t) <= limit else t[:limit].rstrip() + "…"


def _clock(t: dt.datetime, ampm: bool = True) -> str:
    return t.strftime("%-I:%M" if t.minute else "%-I") + (t.strftime(" %p").lower() if ampm else "")


def _day(day: dt.date, today: dt.date) -> str:
    n = (day - today).days
    return {-1: "yesterday", 0: "today", 1: "tomorrow"}.get(n) or (f"on {day:%A}" if abs(n) < 7 else f"on {day:%A %-d %B}")


def _span(a: dt.datetime, b: dt.datetime) -> str:
    if a.date() != b.date() and b - a > dt.timedelta(hours=6):
        return f"{a:%A} {_clock(a)} to {b:%A} {_clock(b)}"
    return f"{_clock(a, a.strftime('%p') != b.strftime('%p'))} to {_clock(b)}"


_COMMON = {"the", "and", "for", "with", "from", "class", "lecture", "lab", "labs", "tutorial", "seminar", "practical", "session",
           "meeting", "meet", "call", "sync", "review", "weekly", "daily", "monthly", "team", "project", "room", "hall",
           "online", "zoom", "work", "block", "test", "exam", "quiz", "report", "assignment", "discussion", "about", "new",
           "today", "tomorrow", "prof", "sir", "home", "office"}


def _own_words(title: str) -> list[str]:
    """The words that make a title this one and no other ("Physics lab": physics)."""
    return list(dict.fromkeys(w for w in names.words(title) if len(w) > 2 and not w.isdigit() and w not in _COMMON))


def fits(title: str, text: str) -> bool:
    """Is this text about that title? Whole words only: every word of its own, or two of them when it has more."""
    want = _own_words(title)
    return bool(want) and len(set(want) & set(names.words(text))) >= min(2, len(want))


# ---------------------------------------------------------------- finders: pure functions over what gather() read
def _offer(kind: str, key: str, title: str, why: str, yes: str, tool: str, args: dict, *, expires: float, weight: int,
           evidence=(), say: str = "", say_from: float = 0.0, needs=(), **extra) -> dict:
    """say: how it is said aloud ("" = only shown), not before say_from. needs: the sources that, once read, take it back
    when it is no longer found; empty = it stays until it runs out."""
    return {"kind": kind, "key": f"{kind}:{key}", "title": title, "why": why, "evidence": [_clean(e, 90) for e in evidence][:3],
            "yes": yes, "tool": tool, "args": args, "expires": expires, "weight": weight, "say": say, "say_from": say_from,
            "needs": list(needs), **extra}


_LENGTHS = (90, 60)                             # minutes worth blocking


def _clear(events: list[dict], reminders: list[dict], a: dt.datetime, b: dt.datetime) -> bool:
    return not any(e["busy"] and e["start"] < b and e["end"] > a for e in events) and \
        not any(a.timestamp() - 1800 < (x.get("at") or 0) < b.timestamp() for x in reminders if not x.get("done"))


def free_slot(events: list[dict], reminders: list[dict], now: dt.datetime, until: dt.datetime,
              hours: tuple[int, int] = (8, 22)) -> tuple[dt.datetime, dt.datetime] | None:
    """The first really free stretch in waking hours, from an hour from now and ending by `until`, or None."""
    first = now.replace(second=0, microsecond=0) + dt.timedelta(minutes=60)
    first += dt.timedelta(minutes=-first.minute % 30)
    for length in _LENGTHS:
        a, step = first, dt.timedelta(minutes=30)
        while (b := a + dt.timedelta(minutes=length)) <= until:
            day = a.replace(hour=0, minute=0)
            if day + dt.timedelta(hours=hours[0]) <= a and b <= day + dt.timedelta(hours=hours[1]) and \
                    _clear(events, reminders, a, b):
                return a, b
            a += step
    return None


# Time is offered only for what takes time and has a name for it: a list of work, not a list of exceptions, so "Haircut",
# "Gym" or "Watch the final" never get 90 minutes.
_WORK = re.compile(
    r"\b(?:assignments?|homework|hw|take-home|tutorial sheets?|lecture notes|reports?|essays?|projects?|problem sets?|psets?|worksheets?|problem sheets?|thesis|dissertation|"
    r"papers?|presentations?|slides|slide deck|deck|poster|record book|lab (?:record|file|manual|work)|labs? \d+|case stud(?:y|ies)|"
    r"proposals?|drafts?|applications?|portfolio|resume|résumé|cv|chapters?|exercises|coding|coursework|capstone|"
    r"research|revision|syllabus|readme)\b"
    r"|^(?:please |start |finish |complete |continue )*(?:study|revise|learn|prepare|prep|practi[sc]e|write|read|solve|code|build|"
    r"design|implement|debug|research|summari[sz]e|finish|go through|work on)\b", re.I)
# Errands, even with such a word in them: over in minutes, or not done at a desk.
# (Not "text", "book", "water" or "get": "Text mining project", "Book review essay".)
_ERRAND = re.compile(r"^(?:buy|call|ring|phone|pay|pick up|message|mail|email|send|reply|return|renew|order|collect|"
                     r"ask|tell|drop|cancel|check|print|attend|go to|watch|meet|visit|join|"
                     r"bring|pack|remind)\b", re.I)
_EXAM = re.compile(r"\b(?:exam|examination|midterm|quiz|viva)s?\b", re.I)
_AN_EXAM = re.compile(r"\b(?:exam|examination|mid-?term|mid-?sem|end-?sem|quiz)s?\b|\bviva(?: voce)?\W*$", re.I)    # ("Viva" is a name too)
_NOT_AN_EXAM = re.compile(r"\b(?:results?|party|night|duty|forms?|fees?|holidays?|leave|break|over|end of|after|with|revision|prep\w*|"
                          r"study|lunch|dinner|birthday|meeting|registration|review|discussion|marks|ticket|schedule|timetable|cancelled|"
                          r"postponed|no|club|talk|seminar|workshop|booking|syllabus|pattern)\b", re.I)
_BLOCKED = re.compile(r"^(?:work on|study|revis\w+|prep\w*|practi[sc]e|write|read|learn|solve|finish)\b[: ]*", re.I)
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]{0,6}"
_WEEKDAY = r"(?:mon|tues|wednes|thurs|fri|satur|sun)day"
# "before Friday" and "until Friday" are left out: they say when something opens or stays shut as often as when it is due.
_DUE = re.compile(r"\b(?:due|by|deadline|last date|last day)\b(?:\s+(?:is|on|for|to submit|by|date|now|extended|to))*[\s:,-]*"
                  rf"(?:(?:{_WEEKDAY},?\s+(?:the\s+)?)?(?P<date>\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTH}|{_MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?|"
                  r"\d{4}-\d\d-\d\d)(?:,?\s+(?P<year>20\d\d))?"
                  rf"|(?P<day>today|tonight|tomorrow|{_WEEKDAY})(?!,?\s*\(?\d{{1,2}}\s*[/.-]\s*\d{{1,2}}(?!\d*\s*[ap]\.?m)))\b", re.I)
_NEWS = re.compile(r"\b(?:closed|suspended|received|receipt|paid|results?|marks (?:are |will be )?(?:out|released|published|uploaded)|opens|opening|cancell?ed|postponed|graded|"
                   r"was due|were due|(?<!be )submitted|(?<!be )completed|thank(?:s| you)|confirmation)\b", re.I)


def mail_due(row: dict, today: dt.date) -> dt.date | None:
    """The day a mail's subject says something is due. "Friday" and "tomorrow" count from the day it came, so without
    that day only a full date is taken. A full date beside a weekday is the one that counts."""
    from jarvis.tasks import parse_due
    m = _DUE.search(str(row.get("subject", "")))
    if not m:
        return None
    came = dt.date.fromtimestamp(row["at"]) if row.get("at") else None
    if came is None and not m["date"]:
        return None
    iso = parse_due(f"by {m['date'] or m['day']}", came or today)
    if not iso or (m["year"] and iso[:4] != m["year"]):
        return None
    return dt.date.fromisoformat(iso)


def _mail_work(subject: str) -> str:
    """What a mail wants done, without "Re:" and without the date behind it; "" when it only tells him something."""
    if _NEWS.search(subject):
        return ""
    name = re.sub(r"^(?:(?:re|fwd?|reminder|gentle reminder|important|urgent)\s*[:!-]\s*)+", "", subject.strip(), flags=re.I)
    cut = min((m.start() for m in (_DUE.search(name), re.search(r"\b(?:due|deadline|last date|last day)\b", name, re.I)) if m), default=len(name))
    name = name[:cut].strip(" ,;:-–(") or name
    name = re.sub(r"[\s,:-]*\b(?:is |are |has been )?(?:now )?(?:released|published|uploaded|(?:to|must) be (?:submitted|completed))$", "", name, flags=re.I) or name
    return name if _WORK.search(name) and not _ERRAND.match(name) else ""


def _is_exam(title: str) -> bool:
    return bool(_AN_EXAM.search(title)) and not _NOT_AN_EXAM.search(title) and not _ERRAND.match(title)


_FILLER = {"the", "a", "an", "for", "of", "in", "to", "due", "submit", "submission", "finish", "complete", "my", "do", "and", "on", "work"}


def _bare(title: str) -> set[str]:
    return {"exam" if _EXAM.fullmatch(w) else w for w in names.words(title)} - _FILLER


def _same(a: str, b: str) -> bool:
    """Two names for one piece of work: "OS assignment 2" and "Submit OS Assignment 2", "Physics exam" and "Physics midterm"."""
    x, y = _bare(a), _bare(b)
    return bool(x) and bool(y) and (x <= y or y <= x)


def _due_things(data: dict, now: dt.datetime):
    """(title, day it is due, done by this moment, where it comes from, sources that can take it back, is it an exam)."""
    from jarvis.tools import exams
    end = dt.timedelta(hours=data["hours"][1])
    midnight = dt.datetime.combine
    for t in data["tasks"]:
        if re.fullmatch(r"\d{4}-\d\d-\d\d", str(t.get("due"))) and not t.get("done") and _WORK.search(t["title"]) \
                and not _ERRAND.match(t["title"]):
            day = dt.date.fromisoformat(t["due"])
            yield t["title"], day, midnight(day, dt.time()) + end, "On your task list", ["calendar", "tasks"], False
    for subject, day in exams.noted(data["reminders"]):
        yield f"{subject} exam", day, midnight(day, dt.time()), "An exam you noted", ["calendar", "tasks"], True
    for e in data["events"] or []:
        if _is_exam(e["title"]) and e["start"] > now:
            yield e["title"], e["start"].date(), e["start"], "In your calendar", ["calendar"], True
    for r in sorted(data["mail"] or [], key=lambda r: -(r.get("at") or 0)):      # the newest word on a deadline counts
        day = mail_due(r, now.date()) if r.get("score", 0) >= 2 else None
        if day and (name := _mail_work(r["subject"])):    # (reading the mail does not do the work, so nothing takes this one back)
            yield name, day, midnight(day, dt.time()) + end, f"Mail from {r['sender']}", [], False


def _again(new, old) -> bool:
    """Is this the same piece of work as one already found, from another place or an older mail?"""
    (title, day, _, source, _, exam), (title2, day2, _, source2, _, exam2) = new, old
    if source == source2 == "On your task list":
        return False                            # he wrote both down himself
    if source.startswith("Mail from") and source2.startswith("Mail from"):
        return source == source2 and _same(title, title2)        # whatever day it said before
    return _same(title, title2) and abs((day - day2).days) <= (1 if exam or exam2 else 0)


def _finished(thing, tasks: list[dict]) -> bool:
    """He ticked off this very work: a mail about it does not bring it back. Last week's lab report is not this week's."""
    for t in tasks:
        if t.get("done") and _bare(t["title"]) == _bare(thing[0]):
            due = str(t.get("due") or "")
            if not re.fullmatch(r"\d{4}-\d\d-\d\d", due) or abs((dt.date.fromisoformat(due) - thing[1]).days) <= 1:
                return True
    return False


def find_deadlines(data: dict, now: dt.datetime, held: dict | None = None) -> list[dict]:
    """Something due within 3 days, and a free slot for it. No slot, or a calendar that cannot be read: nothing is said.
    held: the slots already offered (key -> (start, end)), kept while they are still free. No hour is offered twice."""
    if data["events"] is None:
        return []
    out, held = [], {k: v for k, v in (held or {}).items() if k.startswith("deadline:")}
    things: list = []
    for thing in _due_things(data, now):
        if not any(_again(thing, x) for x in things) and not (thing[3].startswith("Mail from") and _finished(thing, data["tasks"])):
            things.append(thing)
    for title, day, until, source, needs, exam in sorted(things, key=lambda x: x[1]):
        left = (day - now.date()).days
        # (a revision plan has something for every day: each is brought up when its day is near, not three days ahead)
        if not 0 <= left <= (1 if re.match(r"revis", title, re.I) else 3) or any(_BLOCKED.match(e["title"]) and e["end"] > now and
                                     _same(title, _BLOCKED.sub("", e["title"])) for e in data["events"]):
            continue                            # not near, or he already has time set aside for it
        name, key = _clean(title), f"deadline:{' '.join(names.words(title))[:80]}:{day}"
        taken = data["events"] + [{"busy": True, "start": x, "end": y} for k, (x, y) in held.items() if k != key]
        a, b = held.get(key) or (None, None)
        if not (a and a > now and b <= until and _clear(taken, data["reminders"], a, b)):
            slot = free_slot(taken, data["reminders"], now, until, data["hours"])
            if slot is None:
                continue
            a, b = slot
        held[key] = (a, b)
        when, due = f"{_span(a, b)} {_day(a.date(), now.date())}", _day(day, now.date())
        verb = "is due" if not exam else "start" if re.search(r"s$", name) and not re.search(r"physics$|maths?$", name, re.I) else "is"
        block = name if _BLOCKED.match(name) else f"Study for: {name}" if exam else f"Work on: {name}"
        out.append(_offer("deadline", key.partition(":")[2], f"Block {when} for “{name}”?", f"“{name}” {verb} {due}, and that time is free.",
                          "Block it", "add_calendar_event",
                          {"title": block, "start": f"{a:%Y-%m-%d %H:%M}", "minutes": int((b - a).seconds / 60)},
                          expires=a.timestamp(), weight=90 if left <= 1 else 70, evidence=[source, f"Free {when}"],
                          say=f"Sir, “{name}” {verb} {due}. Shall I block {when} for it?" if left <= 1 else "",
                          needs=needs, slot=[a.timestamp(), b.timestamp()], near=left <= 1))
    return out


def _other_place(a: str, b: str) -> bool:
    """Two real places apart. Rooms of one building ("AB1-204", "AB2-110") and online links are not."""
    if any(not p or re.search(r"https?:|zoom|teams|meet|online", p, re.I) for p in (a, b)):
        return False
    wa, wb = ({w for w in re.sub(r"\d", " ", " ".join(names.words(p))).split() if len(w) > 1 and w not in _COMMON | {"floor", "block", "building"}}
              for p in (a, b))
    return bool(wa) and bool(wb) and not wa & wb


def _one_thing(a: dict, b: dict) -> bool:
    """One class in two calendars, or a quiz inside its own lab hour."""
    return (a["start"], a["end"]) == (b["start"], b["end"]) and (fits(a["title"], b["title"]) or fits(b["title"], a["title"])) or \
        bool(a["place"]) and a["place"] == b["place"] and a["start"] <= b["start"] and b["end"] <= a["end"] and (fits(a["title"], b["title"]) or fits(b["title"], a["title"]))


def find_clashes(data: dict, now: dt.datetime) -> list[dict]:
    rows = [e for e in data["events"] or [] if not e["all_day"] and e["busy"] and e["start"] > now and e["end"] > e["start"]]
    out = []
    for i, a in enumerate(rows):
        for b in rows[i + 1:]:
            if b["start"] - a["end"] >= dt.timedelta(minutes=5):
                break
            overlap = b["start"] < a["end"]
            if a["title"] == b["title"] or _one_thing(a, b) or not (overlap or _other_place(a["place"], b["place"])):
                continue                        # (the same event in two calendars is no clash)
            x, y, when = _clean(a["title"]), _clean(b["title"]), f"{_day(b['start'].date(), now.date())} at {_clock(b['start'])}"
            title = f"“{x}” and “{y}” overlap {when}" if overlap else f"No gap between “{x}” and “{y}” {when}"
            first = a["start"].timestamp()
            near = first - now.timestamp() < 86400
            # By weekday and hour, not by date: two classes that clash every week are told once.
            out.append(_offer("clash", f"{'|'.join(sorted((a['title'], b['title'])))}:{b['start']:%a %H:%M}", title,
                              "Both are in your calendar, and you cannot be at both in full." if overlap else
                              "One ends as the other starts, in different places.", "Open Calendar", "open_app", {"name": "Calendar"},
                              expires=first, weight=85 if near else 60, say=f"Sir, a clash: {title}. Shall I open Calendar?", needs=["calendar"],
                              evidence=[f"{_clean(e['title'], 40)}: {_span(e['start'], e['end'])}"
                                        + (f", {_clean(e['place'], 30)}" if e["place"] else "") for e in (a, b)],
                              # said the evening before, or at once when it is seen later than that
                              say_from=dt.datetime.combine(a["start"].date(), dt.time()).timestamp() - 6 * 3600))
    return out


def _soon(events: list[dict] | None, now: dt.datetime) -> list[dict]:
    return [e for e in events or [] if not e["all_day"] and 600 <= (e["start"] - now).total_seconds() <= 1800]


_BILL = re.compile(r"(?:\b|_)(?:bills?|invoices?|receipts?)(?:\b|_)", re.I)


def find_get_ready(data: dict, now: dt.datetime) -> list[dict]:
    """What goes with the class or meeting that starts in 10 to 30 minutes. Nothing related: no card."""
    out = []
    for e in _soon(data["events"], now):
        what = [({"kind": "mail", "ref": r["id"]}, f"Mail: {_clean(r['subject'], 50)} ({_clean(r['sender'], 25)})")
                for r in data["mail"] or [] if r.get("source") == "mailapp" and _usable(r.get("id")) and fits(e["title"], r["subject"])][:1]
        what += [({"kind": "file", "ref": p}, f"File: {Path(p).name}") for p in data["files"] if fits(e["title"], Path(p).stem) and not _BILL.search(Path(p).stem)][:1 if what else 2]
        what += [({"kind": "note", "ref": i}, f"Note: {name}") for i, name in data["notes"] if fits(e["title"], name)][:1]
        if what:
            name = _clean(e["title"])
            # By what it would open, not by date: the same slides before every class would be told every other day.
            refs = "|".join(sorted(w["ref"] for w, _ in what))
            out.append(_offer("get_ready", f"{e['title']}:{refs}", f"“{name}” is at {_clock(e['start'])}. Open what goes with it?",
                              "These have its name in their title.", "Open them" if len(what) > 1 else "Open it", "open_related",
                              {"items": [w for w, _ in what]}, expires=e["start"].timestamp(), weight=95, evidence=[label for _, label in what],
                              say=f"Sir, “{name}” is at {_clock(e['start'])}. Shall I open what goes with it?", event=_event_key(e)))
    return out


def _event_key(e: dict) -> str:
    return f"{e['title']}:{e['start']:%Y-%m-%d %H:%M}"


def _usable(message_id) -> bool:
    from jarvis.tools.mail import usable_id
    return usable_id(str(message_id or ""))


_ASKS = re.compile(r"\?(?=[\s\"')]|$)|\b(?:please (?:reply|respond|confirm|advise)|let me know|get back to me|rsvp|"
                   r"(?:awaiting|waiting for) your|your (?:thoughts|confirmation|response|reply))\b", re.I)
_NOT_A_PERSON = re.compile(r"^(?:info|support|team|hello|hi|news|offers?|billing|updates?|alerts?|sales|careers|jobs|service|contact|"
                           r"orders?|security|accounts?|marketing|promo\w*|notifications?|receipts?|rides?|delivery|feedback|surveys?|members?)(?:[-._+]\w+)*@", re.I)


def _company(row: dict) -> bool:
    """A sender called like its own domain (Uber, uber.com) is a company, whatever stands before the @."""
    sender, labels = names.words(row.get("sender", "")), row.get("address", "").lower().partition("@")[2].split(".")[:-1]
    return bool(sender) and any(len(x) > 2 and x in (sender[0], "".join(sender)) for x in labels)


def asks(text: str) -> bool:
    """Does a mail ask him something? Only in its own words, not in the older mail quoted below them."""
    own = re.split(r"(?m)^(?:>|On .{5,120} wrote:|-+ ?Original Message|From: )", str(text or ""))[0]
    return bool(_ASKS.search(re.sub(r"https?://\S+", " ", own)))


def owed(mail: list[dict] | None, now: dt.datetime, handled: set) -> list[dict]:
    """Mail from a person that came one to four days ago and that Mail does not show as answered, newest first."""
    from jarvis.prepared import needs_reply

    def thread(r):
        return r.get("address", "").lower(), re.sub(r"^(?:(?:re|fwd?)\s*:\s*)+", "", r["subject"].lower())
    rows = [r for r in mail or [] if r.get("source") == "mailapp" and r.get("at") and "replied" in r]
    done = {thread(r) for r in rows if r["replied"] or r["id"] in handled}
    out = {}
    for r in sorted(rows, key=lambda r: -r["at"]):
        if 20 * 3600 <= now.timestamp() - r["at"] <= 4 * 86400 and r.get("score", 0) >= 0 and _usable(r["id"]) and needs_reply(r) \
                and not _NOT_A_PERSON.match(r.get("address", "")) and not _company(r) and thread(r) not in done:
            out.setdefault(thread(r), r)
    return list(out.values())


def find_owed_replies(data: dict, now: dt.datetime) -> list[dict]:
    out = []
    for r in owed(data["mail"], now, data["handled"]):
        if asks(r["subject"]) or asks(r.get("text", "")):
            who, came = _clean(r["sender"], 40), dt.datetime.fromtimestamp(r["at"])
            out.append(_offer("owed_reply", r["id"], f"Draft a reply to {who} about “{_clean(r['subject'])}”?",
                              f"It came on {came:%A}, asks you something, and Mail shows no reply from you.", "Draft a reply", "prepare_reply",
                              {k: str(r.get(k, "")) for k in ("sender", "address", "subject", "date")} | {"message_id": r["id"]},
                              expires=r["at"] + 4 * 86400, weight=50, needs=["mail"],
                              evidence=[f"{who}, {came:%A} at {_clock(came)}", "The draft waits for your OK; nothing is sent"]))
    return out


def find_missed(data: dict, now: dt.datetime) -> list[dict]:
    """One line about the task that was due yesterday and is still open. Older ones are not brought up."""
    day = now.date() - dt.timedelta(days=1)
    slipped = [t for t in data["tasks"] if t.get("due") == day.isoformat() and not t.get("done")]
    if not slipped or now.hour < data["hours"][0]:                  # (just after midnight he may still be at it)
        return []
    t, today = slipped[0], now.replace(hour=0, minute=0, second=0, microsecond=0)
    at = today + (dt.timedelta(hours=18) if now.hour < 16 else dt.timedelta(days=1, hours=9))
    when = f"{_day(at.date(), now.date())} at {_clock(at)}"
    return [_offer("missed", f"{t['id']}:{day}", f"“{_clean(t['title'])}” was due yesterday. Remind you {when}?", "It is still open on your task list.",
                   "Remind me", "add_reminder", {"title": _clean(t["title"], 200), "due": f"{at:%Y-%m-%d %H:%M}"},
                   expires=(today + dt.timedelta(days=1)).timestamp(), weight=40, needs=["tasks"])]


def find_all(data: dict, now: dt.datetime, held: dict | None = None) -> list[dict]:
    out = []
    for finder in (lambda: find_deadlines(data, now, held), lambda: find_clashes(data, now), lambda: find_get_ready(data, now),
                   lambda: find_owed_replies(data, now), lambda: find_missed(data, now)):
        try:
            out += finder()
        except Exception as e:  # noqa: BLE001 - one odd row must not cost him the others
            print(f"[suggestions] {e!r}")
    return out


# ---------------------------------------------------------------- reading (never starts an app, never asks for access)
_mail: dict = {"at": 0.0, "rows": None}
_texts: dict[str, str] = {}                     # message id -> its text, read once while Jarvis runs
_DOCS = {".pdf", ".doc", ".docx", ".ppt", ".pptx", ".key", ".pages", ".numbers", ".xls", ".xlsx", ".csv", ".txt", ".md", ".png", ".jpg", ".jpeg"}


def _hours() -> tuple[int, int]:
    """Waking hours, less his own quiet hours when those run over midnight."""
    from jarvis import autopilot
    w, (a, b) = autopilot.quiet_window(), autopilot.WAKING
    return (max(a, w[1]), min(b, w[0])) if w and w[0] > w[1] else (a, b)


def _handled() -> set:
    """The mails that already have a drafted reply, waiting or dealt with."""
    from jarvis import away, prepared
    return {x.get("message_id") for x in prepared._load()} | {x.get("id") for x in away._load().get("drafts", [])}


async def _read_mail(now: dt.datetime, handled: set) -> list[dict] | None:
    """The Mail app's newest mail, only while it is open, and what mailwatch last read from the other inboxes."""
    from jarvis import mailwatch
    from jarvis.tools import mail
    if time.monotonic() - _mail["at"] > MAIL_EVERY or not _mail["at"]:
        _mail.update(at=time.monotonic(), rows=None)
        if await mail._running("Mail"):
            try:
                _mail["rows"] = await mail.mailapp_rows(everything=True)
            except ToolError as e:
                print(f"[suggestions] mail: {e}")
        for r in owed(_mail["rows"], now, handled)[:3]:
            if not asks(r["subject"]) and r["id"] not in _texts:
                _texts[r["id"]] = await mail.message_text(r["id"], 1500)
    others = [r for r in mailwatch.last_rows if r.get("source") != "mailapp"]
    if _mail["rows"] is None:
        return others or None
    return [{**r, "text": _texts.get(r["id"], "")} for r in _mail["rows"]] + others


def _documents(found: str, title: str) -> list[str]:
    """Of the paths Spotlight gave: his own documents about this title, newest first."""
    home, out = Path.home(), []
    for line in found.splitlines()[:500]:
        p = Path(line)
        if p.suffix.lower() in _DOCS and fits(title, p.stem) and home in p.parents and \
                not any(x.startswith(".") or x.lower() in ("library", "node_modules") for x in p.relative_to(home).parts):
            try:
                out.append((p.stat().st_mtime, line))
            except OSError:
                pass
    return [line for _, line in sorted(out, reverse=True)[:3]]


async def _related(events: list[dict]) -> tuple[list[str], list[tuple[str, str]]]:
    """Files (by Spotlight) and notes (only while Notes is open) named like the events that start soon."""
    from jarvis.tools import mail
    files, notes = [], []
    for e in events[:2]:
        want = sorted(_own_words(e["title"]), key=len)
        if not want:
            continue
        code, out = await registry.sh(["mdfind", "-onlyin", str(Path.home()), "-name", want[-1]], 10)
        if code == 0:
            files += await asyncio.to_thread(_documents, out, e["title"])
        if await mail._running("Notes"):
            code, out = await registry.osa(f'''
set out to ""
tell application "Notes"
    repeat with x in (notes whose name contains {aq(want[-1])})
        set out to out & (id of x) & (ASCII character 31) & (name of x) & linefeed
    end repeat
end tell
return out''', 15)
            if code == 0:
                notes += [tuple(ln.split("\x1f", 1)) for ln in out.splitlines()[:50] if "\x1f" in ln]
    return files, notes


async def gather(now: dt.datetime) -> dict:
    """Everything the finders look at. "events" and "mail" are None when they could not be read; "read": what was."""
    from jarvis import reminders, tasks
    from jarvis.tools import personal
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    events = await asyncio.to_thread(personal.calendar_rows, start, start + dt.timedelta(days=8))
    handled = await asyncio.to_thread(_handled)
    known = {x.get("event") for x in _load()["items"]}
    soon = [e for e in _soon(events, now) if _event_key(e) not in known]
    files, notes = await _related(soon)
    mail = await _read_mail(now, handled)
    read = {"tasks"} | ({"calendar"} if events is not None else set()) | ({"mail"} if _mail["rows"] is not None else set())
    return {"read": read, "events": events, "tasks": await asyncio.to_thread(tasks.list_tasks), "reminders": await asyncio.to_thread(reminders._load),
            "mail": mail, "files": files, "notes": notes, "handled": handled, "hours": _hours()}


# ---------------------------------------------------------------- the store
_ran: set[str] = set()                          # ids whose action was started, even if the file could not be saved


def _load() -> dict:
    d = store.load_json(FILE, dict, "suggestions")
    items, kinds = d.get("items"), d.get("kinds")
    return {**d, "items": [x for x in items if isinstance(x, dict) and {"id", "key", "kind", "state", "at", "expires"} <= set(x)]
            if isinstance(items, list) else [],
            "kinds": {k: v for k, v in kinds.items() if k in KINDS and isinstance(v, dict)} if isinstance(kinds, dict) else {},
            "spoken": [t for t in d.get("spoken") or [] if isinstance(t, (int, float))],
            "unanswered": d["unanswered"] if isinstance(d.get("unanswered"), int) else 0}


def _save(st: dict) -> None:
    try:
        config.save_text(FILE, json.dumps(st, ensure_ascii=False, indent=1))
    except OSError as e:
        print(f"[suggestions] could not save: {e!r}")


def is_on() -> bool:
    return settings.get("proactive", "on") != "off"


def _silent(st: dict, kind: str) -> bool:
    k = st["kinds"].get(kind, {})
    return bool(k.get("never")) or k.get("passes", 0) >= SILENT_AFTER


def _count(st: dict, kind: str, what: str) -> None:
    """what: "yes", "no" or "ignored" (see QUIET_AFTER)."""
    k = st["kinds"].setdefault(kind, {})
    k[what] = k.get(what, 0) + 1
    k["passes"] = 0 if what == "yes" else k.get("passes", 0) + 1


def _open(st: dict, now: float) -> list[dict]:
    return sorted((x for x in st["items"] if x["state"] == "open" and x["expires"] > now and x["id"] not in _ran and not _silent(st, x["kind"])),
                  key=lambda x: (-x.get("weight", 0), x["expires"]))


def open_items(now: float | None = None) -> list[dict]:
    """What the page may see, best first."""
    if not is_on():
        return []
    return [{k: x.get(k) for k in ("id", "kind", "title", "why", "evidence", "yes", "at", "expires")}
            for x in _open(_load(), now or time.time())][:MAX_OPEN]


def proactive() -> dict:
    st = _load()
    return {"on": is_on(), "muted": [k for k in KINDS if _silent(st, k)]}


_shown: list | None = None


def publish(hub=None, proactive_too: bool = False) -> None:
    global _shown
    hub, items = hub or _hub, open_items()
    if items != _shown:
        _shown = items
        hub.emit("suggestions", items=items)
    if proactive_too:
        hub.emit("proactive", **proactive())


def offer(data: dict, now: dt.datetime, seen: bool = True) -> None:
    """One look: run the finders and bring the store up to date. seen: he is at the Mac, so what is open is on view."""
    st, t = _load(), now.timestamp()
    kept = []
    for x in st["items"]:
        if x["state"] == "open" and x["expires"] <= t:
            if not x.get("seen"):
                continue                        # nobody was there to see it: it may be offered again
            x["state"] = "ignored"
            if x["kind"] not in ("deadline", "clash"):      # a free hour that went by, or a clash he settled himself, is no "no"
                _count(st, x["kind"], "ignored")
            if x.get("spoken"):
                st["unanswered"] = st.get("unanswered", 0) + 1
        if x["state"] in ("open", "later") or t - x["at"] < KEEP:
            kept.append(x)
    known = {x["key"]: x for x in kept}
    held = {k: [dt.datetime.fromtimestamp(v) for v in x["slot"]] for k, x in known.items() if x["state"] == "open" and x.get("slot")}
    found = {}
    for f in find_all(data, now, held):
        found.setdefault(f["key"], f)
    kept = [x for x in kept if x["state"] not in ("open", "later") or x["key"] in found or not x.get("needs") or not set(x["needs"]) <= data["read"]]
    for key, f in found.items():
        x = known.get(key)
        if x is None:
            kept.append({**f, "id": uuid.uuid4().hex[:8], "at": t, "state": "open"})
        elif x["state"] == "later" and x.get("until", 0) <= t:
            x.update(f, id=uuid.uuid4().hex[:8], at=t, state="open", seen=False)
        elif x["state"] == "ignored" and f.get("near") and not x.get("again") and t - x["expires"] >= LATER:
            # the hour offered for it went by and it is nearly due: once more, with a new hour
            x.update(f, id=uuid.uuid4().hex[:8], at=t, state="open", seen=False, spoken=None, again=True)
        elif x["state"] == "done" and x["kind"] == "get_ready" and x.get("event") != f.get("event"):
            # he wanted these for the last class too: shown again for this one, not said
            x.update(f, id=uuid.uuid4().hex[:8], at=t, state="open", seen=False, say="")
        elif x["state"] == "open" and any(x.get(k) != f[k] for k in ("title", "why", "args")):
            x.update(f, id=uuid.uuid4().hex[:8])          # a new id: a yes to the old words must not do something else
    st["items"] = kept
    best, per = set(), {}
    for x in _open(st, t):
        per[x["kind"]] = per.get(x["kind"], 0) + 1
        if len(best) < MAX_OPEN and per[x["kind"]] <= PER_KIND:
            best.add(x["id"])
            x["seen"] = bool(x.get("seen") or seen)
    st["items"] = [x for x in kept if x["state"] != "open" or x["id"] in best]      # no room: it is found again if it still matters
    _save(st)


# ---------------------------------------------------------------- saying one aloud
_asked: dict | None = None                      # the one he just heard: {"id", "line", "until"}


def _forget_question(ev: dict) -> None:
    """A permission question or a Stop came after it: his next yes is not for the suggestion."""
    global _asked
    if ev.get("type") in ("permission", "stop"):
        _asked = None


def speak_one(hub, now: dt.datetime) -> str:
    """Say the best one that is worth it, if this is a moment to speak. Returns the line, or ""."""
    global _asked
    from jarvis import autopilot, away, power
    st, t = _load(), now.timestamp()
    limit = 1 if st.get("unanswered", 0) >= UNANSWERED else SPOKEN_A_DAY
    if sum(1 for s in st["spoken"] if dt.date.fromtimestamp(s) == now.date()) >= limit:
        return ""
    if not is_on() or not autopilot.may_speak(hub) or autopilot.quiet_now() or autopilot.quiet_now(now) or power.away(300) or away.is_away():
        return ""
    x = next((x for x in _open(st, t) if x.get("say") and x.get("say_from", 0) <= t and not x.get("spoken")
              and st["kinds"].get(x["kind"], {}).get("passes", 0) < QUIET_AFTER), None)
    if x is None:
        return ""
    x["spoken"] = t
    st["spoken"] = st["spoken"][-20:] + [t]
    st["last"] = {"at": t, **{k: x[k] for k in ("kind", "why", "evidence")}}
    _save(st)                                   # first: a restart must not say it again
    if _forget_question not in hub._listeners:
        hub.subscribe(_forget_question)
    hub.activity(x["say"], "ask")
    hub.say("jarvis", x["say"])
    hub.emit("announce", text=x["say"])
    _asked = {"id": x["id"], "line": x["say"], "until": time.monotonic() + ANSWER_FOR}
    return x["say"]


def _just_asked(hub) -> str:
    """The id of the suggestion his bare "yes" or "no" is about: said within the last minute or so, with nothing said by
    either of them since and no permission question in between. "" when there is none."""
    if _asked is None or time.monotonic() > _asked["until"] or hub.has_pending_permission:
        return ""
    lines = list(hub.transcript)
    if lines and lines[-1].get("role") == "user":
        lines.pop()                             # the answer itself
    return _asked["id"] if lines and lines[-1].get("role") == "jarvis" and lines[-1].get("text") == _asked["line"] else ""


# ---------------------------------------------------------------- his answers
async def answer(item_id: str, what: str, hub=None) -> str:
    """yes, later, no or never, from the page or by voice. Returns the line that says how it went."""
    global _asked
    hub = hub or _hub
    st, t = _load(), time.time()
    x = next((x for x in st["items"] if x["id"] == item_id), None)
    if _asked and _asked["id"] == item_id:
        _asked = None
    if x is None or what not in ("yes", "later", "no", "never"):
        return "That suggestion is no longer open."
    if what == "never":
        return mute(x["kind"], hub)
    if x["state"] == "done" or item_id in _ran:
        return "That one is already done."
    if x["state"] != "open" or x["expires"] <= t:
        return "That suggestion is no longer open."
    st["unanswered"] = 0
    if what == "later":
        x.update(state="later", until=t + LATER)
        line = "Very well. I will bring it up again in three hours if it still matters."
    elif what == "no":
        x["state"] = "no"
        _count(st, x["kind"], "no")
        line = "Very well, I will leave it."
    else:
        if x.get("tool") not in ACTIONS:        # a damaged or edited file
            return "I cannot do that one."
        _ran.add(item_id)                       # before anything is awaited: a second yes finds it taken
        x["state"] = "done"
        line = ""
    _save(st)
    publish(hub, proactive_too=what == "no")
    if line:
        return line
    # A task of its own: a Stop ends this caller, not an event that is half written.
    return await asyncio.shield(keep(asyncio.ensure_future(_carry_out(x, hub))))


_UNSURE = "I got no clear answer, sir, so I cannot tell whether that went through. Please check before you ask again."


async def _carry_out(x: dict, hub) -> str:
    """Do it, then write down how it went: only what was really done counts as done."""
    try:
        how, line = await _do(x)
    except Exception as e:  # noqa: BLE001
        print(f"[suggestions] {e!r}")
        how, line = "unknown", _UNSURE
    st = _load()
    y = next((y for y in st["items"] if y["id"] == x["id"]), None)
    if how == "done":
        _count(st, x["kind"], "yes")
    elif y is not None and how != "unknown":    # still his to decide: open again, or a new hour is looked for
        _ran.discard(x["id"])
        y.update(id=uuid.uuid4().hex[:8], state="open") if how == "failed" else y.update(state="later", until=0)
    _save(st)
    publish(hub, proactive_too=how == "done")
    return line


async def _do(x: dict) -> tuple[str, str]:
    """("done", "failed" (nothing happened), "taken" or "unknown" (it may have happened: never tried twice), the line for him)."""
    if x.get("slot"):                           # the calendar may have changed since it was offered
        from jarvis.tools import personal
        a, b = (dt.datetime.fromtimestamp(v) for v in x["slot"])
        rows = await asyncio.to_thread(personal.calendar_rows, a, b)
        if rows is not None and not _clear(rows, [], a, b):
            return "taken", "That time has been taken since, so I added nothing. I will look for another."
    ok, out = await registry.execute_for_yes(x["tool"], x.get("args") or {})
    if not ok and "timed out" in out.lower():
        return "unknown", _UNSURE
    return ("done", out) if ok else ("failed", f"I could not do that: {out}")


def mute(kind: str, hub=None) -> str:
    st = _load()
    st["kinds"].setdefault(kind, {})["never"] = True
    st["items"] = [x for x in st["items"] if x["kind"] != kind or x["state"] not in ("open", "later")]
    _save(st)
    publish(hub, proactive_too=True)
    return f"Understood. No more suggestions about {KINDS[kind]}."


def unmute(kind: str, hub=None) -> None:
    if kind in KINDS:
        st = _load()
        st["kinds"].setdefault(kind, {}).update(never=False, passes=0)
        _save(st)
        publish(hub, proactive_too=True)


def set_on(on: bool, hub=None) -> str:
    settings.put("proactive", "on" if on else "off")
    publish(hub, proactive_too=True)
    return "Suggestions are on." if on else "Suggestions are off. Say start suggestions to have them back."


_LIST = re.compile(r"(?:so )?what do you suggest|what are your suggestions|"
                   r"(?:show|list|tell) (?:me )?(?:your |the )?suggestions")
_WHY = re.compile(r"why (?:did|do|would) you suggest (?:that|this|it)|why (?:that|this) suggestion")
_OFF = re.compile(r"(?:please )?(?:stop|turn off|disable|no more|pause) (?:all |the |your |making )*suggestions(?: please)?|stop suggesting(?: things)?")
_ON = re.compile(r"(?:please )?(?:start|resume|turn on|enable) (?:the |your |making )*suggestions(?: again)?(?: please)?|start suggesting(?: things)?(?: again)?")
_NEVER = re.compile(r"(?:please )?(?:stop|dont|do not|never|no more) suggest(?:ing)? (?:that|this|it|those|things like that)(?: again| any ?more)?(?: please)?")
_LATER = re.compile(r"(?:no )?(?:later|maybe later|not now|not right now|ask me later|remind me later|in a bit|a bit later)(?: please| thanks| thank you| sir| jarvis)*")


def _listed() -> str:
    items, st = open_items(), _load()
    if not is_on():
        return "Suggestions are off. Say start suggestions to have them back."
    line = " ".join(f"{x['title']}" if x["title"].endswith("?") else f"{x['title']}." for x in items[:3]) or "Nothing worth your time right now."
    if len(items) > 3:
        line += f" And {len(items) - 3} more on the dashboard."
    for k, v in st["kinds"].items():
        if v.get("never"):
            line += f" You asked me to stop suggesting {KINDS[k]}."
        elif v.get("passes", 0) >= QUIET_AFTER:
            line += f" You passed on {KINDS[k]} {v['passes']} times, so I {'stopped offering' if _silent(st, k) else 'only show'} those."
    return line


def _last_said() -> dict | None:
    """The one said aloud last, within a day. After that "that" is something else he and Jarvis talked about."""
    x = _load().get("last")
    return x if isinstance(x, dict) and x.get("kind") in KINDS and time.time() - x.get("at", 0) < 86400 else None


def _why() -> str | None:
    x = _last_said() or next(iter(_open(_load(), time.time())), None)
    return x and " ".join([x["why"], *(f"{e}." for e in x["evidence"])])


async def reply_to(text: str, hub=None) -> str | None:
    """The answer to a request about suggestions, or to the one just said aloud; None when it is about something else."""
    hub = hub or _hub
    t = textnorm.clean(text.replace("’", "'"), "'").replace("'", "")
    if _LIST.fullmatch(t):
        return _listed()
    if _WHY.fullmatch(t):
        return _why()
    if _OFF.fullmatch(t) or _ON.fullmatch(t):
        return set_on(bool(_ON.fullmatch(t)), hub)
    if _NEVER.fullmatch(t):
        last = _last_said()
        return mute(last["kind"], hub) if last else None
    item = _just_asked(hub)
    if not item:
        return None
    if _LATER.fullmatch(t):
        return await answer(item, "later", hub)
    said = answer_of(text)
    if said is None or t.split()[0] in ("stop", "ఆపు"):          # a bare stop only stops him talking
        return None
    return await answer(item, "yes" if said else "no", hub)


# ---------------------------------------------------------------- the loop
async def check(hub=None, now: dt.datetime | None = None, data: dict | None = None) -> None:
    from jarvis import power
    hub = hub or _hub
    if not is_on() or (data is None and power.away(0)):           # off, or locked and dark: nothing is read
        return
    now = now or dt.datetime.now()
    data = await gather(now) if data is None else data
    offer(data, now, seen=not power.away(600))
    publish(hub)
    if not any(e["busy"] and not e["all_day"] and e["start"] <= now < e["end"] for e in data["events"] or []):
        speak_one(hub, now)                                       # (in a class or a meeting the card is enough)


async def run(hub=None) -> None:
    await asyncio.sleep(75)                                       # let start-up finish first
    while True:
        try:
            await check(hub)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            print(f"[suggestions] {e!r}")
        await asyncio.sleep(EVERY)


# ---------------------------------------------------------------- the briefing card
_CLASS = re.compile(r"\b(?:class|lecture|lab|tutorial|seminar|practical|exam|quiz|course)s?\b", re.I)
_CODE = re.compile(r"\b[A-Z]{2,4}[ -]?\d{3,4}\b")                      # CS301
_TRAVEL = re.compile(r"\b(?:flight|train|bus|pnr|cab|gate)\b", re.I)
_MEETING = re.compile(r"\b(?:meeting|meet|call|sync|review|interview|stand-?up|catch[ -]?up|zoom|teams|1:1)\b", re.I)


def day_line(today: list[dict], due: int, now: dt.datetime, reminders: int = 0) -> str:
    """The day in one honest line. today: every event of today, read from the calendar."""
    n = len(today) + due + reminders
    if not n:
        return "A clear day: nothing on the calendar and nothing due."
    start, end = now.replace(hour=0, minute=0, second=0, microsecond=0), now.replace(hour=0, minute=0, second=0, microsecond=0) + dt.timedelta(days=1)
    ahead = [e for e in today if e["all_day"] or e["end"] > now]
    left = [e for e in ahead if e["busy"] and not e["all_day"]]
    woke = start + dt.timedelta(hours=7)             # (a night train does not fill his day)
    hours = sum(max(0.0, (min(e["end"], end) - max(e["start"], woke)).total_seconds()) / 3600 for e in today if e["busy"] and not e["all_day"])
    head = "An exam day." if any(_is_exam(e["title"]) for e in ahead) else "A full day." if n > 4 or hours >= 7 else \
        "A light day." if n <= 2 and hours <= 4 else "A steady day."
    if any(e["all_day"] and e["busy"] for e in ahead):
        return head                             # when he is free inside a whole-day event, only he knows
    if left:
        first, last = min(e["start"] for e in left), max(e["end"] for e in left)
        if first - now >= dt.timedelta(hours=3) and first.hour >= 17:
            return f"{head} Free until {_clock(first)}."
        return head + (f" Free after {_clock(last)}." if last.date() == now.date() else "")
    if ahead:
        return head
    if today:
        return head + " Nothing more on the calendar."
    rest = [f"{k} {word}{'s' if k != 1 else ''}{tail}" for k, word, tail in ((due, "thing", " due"), (reminders, "reminder", "")) if k]
    return f"{head} Nothing on the calendar, {' and '.join(rest)}."


def day_card(rows: list[dict], data: str, events: list[dict] | None, todo: list[dict], waiting: list[dict], now: dt.datetime) -> dict:
    """The briefing event: the counted rows, with what is behind them. Classes, meetings and the line only when the
    calendar was read; without it the rows stay as they were."""
    parts = dict((b.partition("\n")[0].strip().lower(), b.partition("\n")[2]) for b in re.split(r"(?m)^## ", data))

    def lines(word: str) -> list[str]:
        return [ln for k, v in parts.items() if word in k for ln in v.splitlines() if ln.strip() and not ln.startswith("(")]
    news = [{"t": "", "text": _clean(re.sub(r" \[[^\]]*\]$", "", ln), 140)} for ln in lines("headlines")[:3] + lines("ai news")[:3]]
    mails = [m for ln in lines("needs attention") if (m := re.match(r"\w+\. ([^|]*) \| ([^|]*) \|", ln))]
    mail = [{"t": "", "text": f"{_clean(m[1], 40)}: {_clean(m[2], 100)}"} for m in mails[:5]]
    out = [{**r, "label": {"NEWS": "News", "MAIL": "Mail"}.get(r["label"], r["label"]),
            **({"items": i} if (i := {"NEWS": news, "MAIL": mail}.get(r["label"])) else {})} for r in rows]
    if events is None:
        return {"rows": out}
    day, end = now.replace(hour=0, minute=0, second=0, microsecond=0), now.replace(hour=23, minute=59, second=59)
    today = [e for e in events if e["start"] <= end and (e["end"] > day or e["start"] >= day)]
    groups: dict[str, list] = {"Classes": [], "Meetings": [], "Today": []}
    for e in today:
        label = "Classes" if _CLASS.search(e["title"]) or _CODE.search(e["title"]) and not _TRAVEL.search(e["title"]) else "Meetings" if _MEETING.search(e["title"]) else "Today"
        groups[label].append((e["start"].timestamp(), {"t": "all day" if e["all_day"] else f"{max(e['start'], day):%H:%M}", "text": _clean(e["title"], 80)}))
    due = [t for t in todo if not t.get("done") and t.get("due") == now.date().isoformat()]
    later = [x for x in waiting if not x.get("done") and now.timestamp() < (x.get("at") or 0) <= end.timestamp()]
    groups["Today"] += [(x["at"], {"t": f"{dt.datetime.fromtimestamp(x['at']):%H:%M}", "text": _clean(x["title"], 80)}) for x in later]
    groups["Today"] += [(end.timestamp(), {"t": "due", "text": _clean(t["title"], 80)}) for t in due]
    out = [r for r in out if r["label"] != "CALENDAR"]
    for label, got in groups.items():
        items = [i for _, i in sorted(got, key=lambda g: g[0])]
        if items:
            out.append({"label": label, "value": f"{len(items)} today" if label != "Today" else f"{len(items)} thing{'s' if len(items) != 1 else ''}",
                        "items": items[:8]})
    if not any(groups.values()):
        out.append({"label": "Today", "value": "nothing scheduled"})
    return {"rows": out, "line": day_line(today, len(due), now, len(later))}


async def briefing(rows: list[dict], data: str) -> dict:
    """What the briefing event carries. Never fails: at worst the plain rows."""
    from jarvis import reminders, tasks
    from jarvis.tools import personal
    now = dt.datetime.now()
    try:
        day = now.replace(hour=0, minute=0, second=0, microsecond=0)
        events = await asyncio.to_thread(personal.calendar_rows, day, day + dt.timedelta(days=1))
        return day_card(rows, data, events, tasks.list_tasks(), reminders._load(), now)
    except Exception as e:  # noqa: BLE001
        print(f"[suggestions] briefing: {e!r}")
        return {"rows": rows}


# ---------------------------------------------------------------- what a yes does (internal: no model sees these)
async def prepare_reply(sender: str, subject: str, message_id: str, address: str = "", date: str = "") -> str:
    from jarvis import jobs, prepared
    from jarvis.tools import mail
    if jobs.is_stopped():
        raise ToolError("Background work is stopped. Say resume everything first.")
    if not await mail._running("Mail"):
        raise ToolError("Mail is not open, so I cannot read the message.")
    prepared.prepare_for([{"source": "mailapp", "sender": sender, "subject": subject, "id": message_id, "address": address, "date": date}])
    return f"I am drafting a reply to {_clean(sender)}. It will wait for your approval; nothing is sent."


async def open_related(items: list) -> str:
    from jarvis.tools import files
    opened = 0
    for x in items[:3]:
        kind, ref = x.get("kind"), str(x.get("ref", ""))
        if kind == "file":
            try:
                p = files._p(ref)
            except ToolError:
                continue
            if p.suffix.lower() not in _DOCS or not p.is_file():      # documents only: opening anything else could run it
                continue
            code, _ = await registry.sh(["open", str(p)])
        elif kind == "mail" and _usable(ref):
            code, _ = await registry.sh(["open", "message://" + quote(f"<{ref.strip('<> ')}>", safe="")])
        elif kind == "note":
            code, _ = await registry.osa(f'tell application "Notes" to show note id {aq(ref)}', 15)
        else:
            continue
        opened += code == 0
    if not opened:
        raise ToolError("I could not open any of them.")
    return f"Opened {opened} of {len(items)}." if opened < len(items) else "Opened it." if opened == 1 else f"Opened all {opened}."


_S = {"type": "string"}
register(Tool("prepare_reply", "Draft a reply to one mail and hold it for his approval.",
              schema({k: _S for k in ("sender", "subject", "message_id", "address", "date")}, ["sender", "subject", "message_id"]),
              "Mail", 2, prepare_reply, lambda i: f"Drafting a reply to {_clean(i.get('sender'))}", internal=True))
register(Tool("open_related", "Open the mail, files and notes a suggestion showed him.",
              schema({"items": {"type": "array", "items": {"type": "object"}}}, ["items"]), "Files", 2, open_related,
              lambda i: "Opening what goes with it", internal=True))
