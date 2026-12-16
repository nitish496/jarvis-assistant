"""Connectors to the Mac's own apps: Calendar, Reminders, Notes, Contacts, Messages, clipboard."""
from __future__ import annotations

import asyncio
import datetime as dt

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


async def calendar_events(day: str = "today", days: int = 1, include_holidays: bool = False) -> str:
    start = _parse(day).replace(hour=0, minute=0)
    end = start + dt.timedelta(days=max(1, min(14, int(days or 1))))
    code, names = await registry.osa('tell application "Calendar" to get name of calendars', timeout=20)
    if code != 0 and "-600" in names:               # Calendar is closed: open it quietly in the background
        await registry.sh(["open", "-gja", "Calendar"])
        await asyncio.sleep(3.0)
        code, names = await registry.osa('tell application "Calendar" to get name of calendars', timeout=20)
    if code != 0:
        raise _fail("Calendar", names)
    cals = [n.strip() for n in names.split(",") if n.strip()]
    if not include_holidays:
        cals = [n for n in cals if not any(k in n.lower() for k in SKIP_CALENDARS)] or cals
    dates = _as_date("d1", start) + _as_date("d2", end)

    async def one(name: str) -> tuple[str, str | None]:
        script = dates + f'''
set out to ""
tell application "Calendar"
    repeat with e in (every event of calendar {aq(name)} whose start date ≥ d1 and start date < d2)
        set out to out & (summary of e) & " | " & ((start date of e) as string) & " | " & {aq(name)} & linefeed
    end repeat
end tell
return out'''
        code, out = await registry.osa(script, timeout=CAL_LIMIT)
        return name, (out.strip() if code == 0 else None)

    # Each calendar is asked on its own, all at once: one slow calendar no longer holds up the rest.
    results = await asyncio.gather(*(one(n) for n in dict.fromkeys(cals)))
    rows = [r for _, r in results if r]
    slow = [n for n, r in results if r is None]
    text = "\n".join(rows) or "Nothing in the calendar for then."
    if slow:
        text += f"\n(These calendars were too slow and are not included: {', '.join(slow)}.)"
    return text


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
    script = f'''
tell application "Messages"
    set svc to 1st account whose service type = iMessage
    send {aq(text)} to participant {aq(to)} of svc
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
              lambda i: f"Send message to {i.get('to', '')}: {str(i.get('text', ''))[:80]}"))
register(Tool("get_clipboard", "Read the text the user has copied.", schema(), G, 1, get_clipboard,
              lambda i: "Read the clipboard"))
register(Tool("set_clipboard", "Copy text to the clipboard so the user can paste it. Good for handing over a "
              "longer piece of writing, a rewritten prompt, or code.", schema({"text": S}, ["text"]), G, 2,
              set_clipboard, lambda i: "Copied text to the clipboard"))
register(Tool("wait", "Pause for a few seconds, for example while an app or page loads before typing.",
              schema({"seconds": {"type": "number"}}), "System", 1, wait, lambda i: "Waited a moment"))
