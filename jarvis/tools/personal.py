"""Connectors to the Mac's own apps: Calendar, Reminders, Notes, Contacts, Messages, clipboard."""
from __future__ import annotations

import asyncio
import datetime as dt

from jarvis import names
from jarvis.tools import registry
from jarvis.tools.registry import Tool, ToolError, aq, register, schema

S = {"type": "string"}
WHEN = {"type": "string", "description": "Date and time as YYYY-MM-DD HH:MM (24 hour), or YYYY-MM-DD"}


def _fail(app: str, out: str) -> ToolError:
    if "-1743" in out or "not authorized" in out.lower():
        return ToolError(f"macOS is blocking me from {app}. Allow it in System Settings, Privacy and Security, "
                         "Automation.")
    return ToolError(f"{app} did not answer: {out[:160]}")


def _parse(when: str) -> dt.datetime:
    when = str(when).strip().replace("T", " ")
    low = when.lower()
    today = dt.datetime.now().replace(second=0, microsecond=0)
    if low in ("today", "now", ""):
        return today
    if low == "tomorrow":
        return (today + dt.timedelta(days=1)).replace(hour=9, minute=0)
    import re
    days = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    m = re.fullmatch(r"(?:on\s+|next\s+)?(" + "|".join(days) + r")\s*(.*)", low)
    if m:                                                        # "friday 17:00": the next such day
        ahead = (days.index(m.group(1)) - today.weekday()) % 7 or 7
        base = _parse(m.group(2)) if m.group(2) else today.replace(hour=9, minute=0)
        return base.replace(year=today.year, month=today.month, day=today.day) + dt.timedelta(days=ahead)
    m = re.fullmatch(r"(today|tomorrow|tonight)?\s*(?:at\s*)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", low)
    if m and (m.group(1) or m.group(3) or m.group(4)):          # "today 18:00", "tomorrow 9 am", "6 pm"
        hour, minute = int(m.group(2)), int(m.group(3) or 0)
        if m.group(1) == "tonight" and minute < 60 and (hour == 12 and m.group(4) != "pm" or hour < 5 and m.group(4) == "am"):
            return today.replace(hour=hour % 12, minute=minute) + dt.timedelta(days=1)    # tonight at 12, at 1 am: after midnight
        if m.group(4) == "pm" and hour < 12 or m.group(1) == "tonight" and hour < 12 and not m.group(4):
            hour += 12
        if m.group(4) == "am" and hour == 12:
            hour = 0
        if hour < 24 and minute < 60:
            d = today.replace(hour=hour, minute=minute)
            if m.group(1) == "tomorrow" or (not m.group(1) and d < today):   # "6 pm" said at 8 pm: tomorrow
                return d + dt.timedelta(days=1)
            return d
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            d = dt.datetime.strptime(when, fmt)
            return d.replace(hour=9) if fmt == "%Y-%m-%d" else d
        except ValueError:
            pass
    raise ToolError("Give the date as YYYY-MM-DD HH:MM.")


def _as_date(var: str, d: dt.datetime) -> str:
    """AppleScript that builds a date without depending on the Mac's language settings."""
    return (f"set {var} to current date\nset day of {var} to 1\nset year of {var} to {d.year}\n"
            f"set month of {var} to {d.month}\nset day of {var} to {d.day}\n"
            f"set time of {var} to {d.hour * 3600 + d.minute * 60}\n")


SKIP_CALENDARS = ("holidays", "birthdays", "siri suggestions", "scheduled reminders")
CAL_LIMIT = 12.0     # seconds one calendar may take before it is left out


CAL_ASK = 12.0       # seconds to wait for him to answer macOS's own calendar permission question


def _may_ask_calendar() -> bool:
    """May this process ask macOS for the calendar? Only when the app says what for: macOS refuses, and can end, a
    program that asks without that text."""
    import plistlib

    from jarvis import config
    try:
        info = plistlib.loads((config.ROOT / "dist" / "Jarvis.app" / "Contents" / "Info.plist").read_bytes())
    except Exception:  # noqa: BLE001
        return False
    return bool(info.get("NSCalendarsFullAccessUsageDescription"))


def _eventkit(start: dt.datetime, end: dt.datetime, row, may_ask: bool = True) -> list | None:
    """row(event) for every event in the range (each occurrence of a repeating event is worked out), straight from the
    calendar store. None when macOS has not allowed it. may_ask=False: never bring up macOS's permission question.
    Blocking: run it off the main loop."""
    try:
        import EventKit
        from Foundation import NSDate
        kind = EventKit.EKEntityTypeEvent
        state = EventKit.EKEventStore.authorizationStatusForEntityType_(kind)      # 0 not asked yet, 3 full access
        store = EventKit.EKEventStore.alloc().init()
        if state == 0 and may_ask and _may_ask_calendar():
            import threading
            answered = threading.Event()

            def done(granted, error):
                answered.set()
            if hasattr(store, "requestFullAccessToEventsWithCompletion_"):           # macOS 14 and later
                store.requestFullAccessToEventsWithCompletion_(done)
            else:
                store.requestAccessToEntityType_completion_(kind, done)
            answered.wait(CAL_ASK)
            state = EventKit.EKEventStore.authorizationStatusForEntityType_(kind)
            store = EventKit.EKEventStore.alloc().init()
        if state != 3:
            return None
        span = store.predicateForEventsWithStartDate_endDate_calendars_(
            NSDate.dateWithTimeIntervalSince1970_(start.timestamp()), NSDate.dateWithTimeIntervalSince1970_(end.timestamp()), None)
        return [row(e) for e in store.eventsMatchingPredicate_(span) or []]      # (here: events need their store)
    except Exception as e:  # noqa: BLE001
        print(f"[calendar] EventKit: {e!r}")
        return None


def _at(date) -> dt.datetime:
    return dt.datetime.fromtimestamp(date.timeIntervalSince1970())


def _eventkit_events(start: dt.datetime, end: dt.datetime) -> list[tuple[dt.datetime, bool, str, str]] | None:
    """(start, all day, title, calendar) of every event in the range, or None when it cannot be read. Blocking."""
    rows = _eventkit(start, end, lambda e: (_at(e.startDate()), bool(e.isAllDay()), str(e.title() or ""), str(e.calendar().title() or "")))
    return None if rows is None else sorted(rows, key=lambda r: r[0])


def calendar_rows(start: dt.datetime, end: dt.datetime) -> list[dict] | None:
    """For background checks: every event with its end, place and whether it takes up his time. Starts no app and never
    brings up a permission question. None when the calendar cannot be read in full: then nothing may be said about when
    he is free. Blocking."""
    def row(e) -> dict:
        return {"start": _at(e.startDate()), "end": _at(e.endDate()), "all_day": bool(e.isAllDay()),
                "title": " ".join(str(e.title() or "").split()), "place": " ".join(str(e.location() or "").split()),
                "busy": int(e.availability()) != 1,                                             # 1: he marked it "free"
                "out": int(e.status()) == 3 or _declined(e) or _skipped(str(e.calendar().title() or ""))}       # 3: cancelled
    rows = _eventkit(start, end, row, may_ask=False)
    return None if rows is None else sorted((r for r in rows if not r["out"]), key=lambda r: r["start"])


def _declined(e) -> bool:
    """He answered no to this invitation (EKParticipantStatusDeclined is 3)."""
    try:
        return any(p.isCurrentUser() and int(p.participantStatus()) == 3 for p in e.attendees() or [])
    except Exception:  # noqa: BLE001 - an event without guests, or an older macOS
        return False


def _skipped(calendar: str) -> bool:
    return any(k in calendar.lower() for k in SKIP_CALENDARS)


NO_REPEATS = ("(Repeating events may be missing: macOS has not given me full access to the calendar. Allow Jarvis in System "
              "Settings, Privacy and Security, Calendars.)")


async def calendar_events(day: str = "today", days: int = 1, include_holidays: bool = False) -> str:
    start = _parse(day).replace(hour=0, minute=0)
    end = start + dt.timedelta(days=max(1, min(14, int(days or 1))))
    found = await asyncio.to_thread(_eventkit_events, start, end)
    if found is not None:
        if not include_holidays:
            found = [r for r in found if not _skipped(r[3])]
        rows = [f"{' '.join(title.split())} | {at.strftime('%A, %d %B %Y')}{', all day' if whole else at.strftime(' at %H:%M')} | {cal}"
                for at, whole, title, cal in found]
        return "\n".join(rows) or "Nothing in the calendar for then."
    # Without that access the Calendar app is asked. It gives a repeating event only on its first date.
    ask = '''
set AppleScript's text item delimiters to linefeed
tell application "Calendar" to set out to (name of calendars) as string
set AppleScript's text item delimiters to ""
return out'''
    code, listed = await registry.osa(ask, timeout=20)
    if code != 0 and "-600" in listed:               # Calendar is closed: open it quietly in the background
        await registry.sh(["open", "-gja", "Calendar"])
        await asyncio.sleep(3.0)
        code, listed = await registry.osa(ask, timeout=20)
    if code != 0:
        raise _fail("Calendar", listed)
    # By place, not by name: two accounts can both have a calendar called Home.
    cals = [(i, n.strip()) for i, n in enumerate(listed.split("\n"), 1) if n.strip()]
    if not include_holidays:
        cals = [c for c in cals if not _skipped(c[1])] or cals
    dates = _as_date("d1", start) + _as_date("d2", end)

    async def one(at: int, name: str) -> tuple[str, int, str]:
        script = dates + f'''
set out to ""
tell application "Calendar"
    repeat with e in (every event of calendar {at} whose start date < d2 and end date > d1)
        set out to out & (summary of e) & " | " & ((start date of e) as string) & " | " & {aq(name)} & linefeed
    end repeat
end tell
return out'''
        code, out = await registry.osa(script, timeout=CAL_LIMIT)
        return name, code, out.strip()

    # Each calendar is asked on its own, all at once: one slow calendar no longer holds up the rest.
    results = await asyncio.gather(*(one(*c) for c in cals))
    text = "\n".join(out for _, code, out in results if code == 0 and out) or "Nothing in the calendar for then."
    slow = [n for n, code, _ in results if code == 124]
    broken = [n for n, code, _ in results if code not in (0, 124)]
    if slow:
        text += f"\n(These calendars were too slow and are not included: {', '.join(slow)}.)"
    if broken:
        text += f"\n(These calendars could not be read and are not included: {', '.join(broken)}.)"
    return f"{text}\n{NO_REPEATS}"


async def add_calendar_event(title: str, start: str, minutes: int = 60, calendar: str = "") -> str:
    d1 = _parse(start)
    d2 = d1 + dt.timedelta(minutes=max(5, int(minutes or 60)))
    cal = f"calendar {aq(calendar)}" if calendar else "first calendar whose writable is true"
    script = _as_date("d1", d1) + _as_date("d2", d2) + f'''
tell application "Calendar"
    tell ({cal})
        make new event with properties {{summary:{aq(title)}, start date:d1, end date:d2}}
    end tell
end tell'''
    code, out = await registry.osa(script, timeout=30)
    if code != 0:
        raise _fail("Calendar", out)
    return f"Added {title} on {d1.strftime('%A %d %B at %H:%M')}."


async def list_reminders() -> str:
    script = '''
set out to ""
tell application "Reminders"
    repeat with r in (reminders whose completed is false)
        set line_ to name of r
        try
            if due date of r is not missing value then set line_ to line_ & " | due " & ((due date of r) as string)
        end try
        set out to out & line_ & linefeed
    end repeat
end tell
return out'''
    code, out = await registry.osa(script, timeout=45)
    if code != 0:
        raise _fail("Reminders", out)
    rows = out.strip().splitlines()
    return "\n".join(rows[:25]) or "No open reminders."


async def add_reminder(title: str, due: str = "") -> str:
    if due:
        d = _parse(due)
        if d <= dt.datetime.now():         # it would be spoken this minute, and he would be told it is set for later
            raise ToolError(f"{d.strftime('%A %d %B at %H:%M')} has already passed. Ask him what time he means.")
        script = _as_date("d1", d) + f'tell application "Reminders" to make new reminder with properties ' \
                                     f'{{name:{aq(title)}, remind me date:d1}}'
    else:
        script = f'tell application "Reminders" to make new reminder with properties {{name:{aq(title)}}}'
    code, out = await registry.osa(script, timeout=30)
    if code != 0:
        raise _fail("Reminders", out)
    if due:
        from jarvis import reminders
        reminders.add(title, d)                        # Jarvis also speaks it at that time
    return "Reminder set" + (f" for {d.strftime('%A %d %B at %H:%M')}." if due else ".")


async def create_note(title: str, body: str = "") -> str:
    import html
    text = f"<h1>{html.escape(str(title))}</h1>" + "".join(f"<div>{html.escape(line)}</div>" for line in str(body).splitlines())
    code, out = await registry.osa(f'tell application "Notes" to make new note with properties {{body:{aq(text)}}}',
                                   timeout=30)
    if code != 0:
        raise _fail("Notes", out)
    return f"Saved the note {title}."


async def search_notes(query: str) -> str:
    script = f'''
set out to ""
tell application "Notes"
    set hits to (notes whose name contains {aq(query)} or plaintext contains {aq(query)})
    set n to 0
    repeat with x in hits
        set t to plaintext of x
        if (length of t) > 600 then set t to text 1 thru 600 of t
        set out to out & "## " & (name of x) & linefeed & t & linefeed
        set n to n + 1
        if n ≥ 3 then exit repeat
    end repeat
end tell
return out'''
    code, out = await registry.osa(script, timeout=45)
    if code != 0:
        raise _fail("Notes", out)
    return out.strip() or f"No note mentions {query}."


async def find_contact(name: str) -> str:
    script = f'''
set out to ""
tell application "Contacts"
    repeat with p in (people whose name contains {aq(name)})
        set out to out & (name of p)
        repeat with e in emails of p
            set out to out & " | " & (value of e)
        end repeat
        repeat with ph in phones of p
            set out to out & " | " & (value of ph)
        end repeat
        set out to out & linefeed
    end repeat
end tell
return out'''
    code, out = await registry.osa(script, timeout=30)
    if code != 0:
        raise _fail("Contacts", out)
    return "\n".join(out.strip().splitlines()[:8]) or f"No contact called {name}."


async def send_message(to: str, text: str) -> str:
    from jarvis.tools.mail import _aqml                  # keeps line breaks; aq() would turn them into spaces
    if not text.strip():
        raise ToolError("What should the message say?")
    script = f'''
tell application "Messages"
    set svc to 1st account whose service type = iMessage
    send {_aqml(text)} to participant {aq(to)} of svc
end tell'''
    code, out = await registry.osa(script, timeout=30)
    if code != 0:
        raise _fail("Messages", out)
    return f"Sent to {to}."


async def get_clipboard() -> str:
    code, out = await registry.sh(["pbpaste"])
    return out[:3000] or "The clipboard is empty."


async def set_clipboard(text: str) -> str:
    p = await asyncio.create_subprocess_exec("pbcopy", stdin=asyncio.subprocess.PIPE)
    await p.communicate(str(text).encode())
    return "Copied. He can paste it with command V."


async def wait(seconds: float = 2.0) -> str:
    await asyncio.sleep(max(0.2, min(20.0, float(seconds or 2))))
    return "Waited."


G = "Personal"
register(Tool("calendar_events", "Events in the Calendar app. day is 'today', 'tomorrow' or YYYY-MM-DD; days is "
              "how many days to cover.", schema({"day": S, "days": {"type": "integer"}, "include_holidays": {"type": "boolean"}}), G, 1,
              calendar_events,
              lambda i: "Checked the calendar"))
register(Tool("add_calendar_event", "Add an event to the Calendar app.",
              schema({"title": S, "start": WHEN, "minutes": {"type": "integer"}, "calendar": S}, ["title", "start"]),
              G, 2, add_calendar_event, lambda i: f"Adding to calendar: {i.get('title', '')}"))
register(Tool("list_reminders", "Open reminders in the Reminders app.", schema(), G, 1, list_reminders,
              lambda i: "Checked reminders"))
register(Tool("add_reminder", "Add a reminder to the Reminders app (it alerts on the phone too).",
              schema({"title": S, "due": WHEN}, ["title"]), G, 2, add_reminder,
              lambda i: f"Reminder: {i.get('title', '')}"))
register(Tool("create_note", "Save a new note in the Notes app.", schema({"title": S, "body": S}, ["title"]), G, 2,
              create_note, lambda i: f"Note: {i.get('title', '')}"))
register(Tool("search_notes", "Find notes in the Notes app that mention some text.", schema({"query": S}, ["query"]),
              G, 1, search_notes, lambda i: f"Searched notes for {i.get('query', '')}"))
register(Tool("find_contact", "Look up a person's email and phone in Contacts.", schema({"name": S}, ["name"]), G, 1,
              find_contact, lambda i: f"Looked up {i.get('name', '')}"))
register(Tool("send_message", "Send an iMessage or text from the Messages app. to is a phone number or email. "
              "Asks the user first.", schema({"to": S, "text": S}, ["to", "text"]), G, 3, send_message,
              lambda i: f"Send message to {i.get('to', '')}: {names.short(i.get('text', ''))}"))
register(Tool("get_clipboard", "Read the text the user has copied.", schema(), G, 1, get_clipboard,
              lambda i: "Read the clipboard"))
register(Tool("set_clipboard", "Copy text to the clipboard so the user can paste it. Good for handing over a "
              "longer piece of writing, a rewritten prompt, or code.", schema({"text": S}, ["text"]), G, 2,
              set_clipboard, lambda i: "Copied text to the clipboard"))
register(Tool("wait", "Pause for a few seconds, for example while an app or page loads before typing.",
              schema({"seconds": {"type": "number"}}), "System", 1, wait, lambda i: "Waited a moment"))
