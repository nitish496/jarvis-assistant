"""Mail tools: read the inbox of the Mac's Mail app, open a draft, send (sending always asks)."""
from __future__ import annotations

from typing import Optional

from jarvis.tools import registry
from jarvis.tools.registry import Tool, ToolError, aq, register, schema

S = {"type": "string"}
SCAN = 80            # how far back in the inbox to look
_HELPERS = '''
on clean(t)
    set AppleScript's text item delimiters to {return, linefeed, tab}
    set parts to text items of (t as string)
    set AppleScript's text item delimiters to " "
    set t to parts as string
    set AppleScript's text item delimiters to ""
    return t
end clean
'''


def _fail(out: str) -> ToolError:
    low = out.lower()
    if "not authorized" in low or "-1743" in low:
        return ToolError("macOS is blocking me from the Mail app. Allow it in System Settings, Privacy and "
                         "Security, Automation.")
    return ToolError(f"The Mail app did not answer: {out[:200]}")


async def check_mail(unread_only: bool = True, limit: int = 5, account: str = "") -> str:
    limit = max(1, min(15, int(limit or 5)))
    script = _HELPERS + f'''
tell application "Mail"
    set out to ""
    set n to 0
    set total to count of messages of inbox
    if total > {SCAN} then set total to {SCAN}
    repeat with i from 1 to total
        set m to message i of inbox
        set acc to name of account of mailbox of m
        if ({'true' if not unread_only else 'read status of m is false'}) and ({aq(account)} is "" or acc contains {aq(account)}) then
            set n to n + 1
            set out to out & i & ". " & my clean(extract name from sender of m) & " | " & my clean(subject of m) & " | " & (date received of m as string) & " | " & acc & linefeed
            if n ≥ {limit} then exit repeat
        end if
    end repeat
    return "UNREAD " & (unread count of inbox) & linefeed & out
end tell'''
    code, out = await registry.osa(script, timeout=30)
    if code != 0:
        raise _fail(out)
    head, _, rows = out.partition("\n")
    rows = rows.strip()
    kind = "unread " if unread_only else ""
    if not rows:
        return f"No {kind}mail found in the newest {SCAN} messages. Unread count: {head.replace('UNREAD ', '')}."
    return (f"Unread count: {head.replace('UNREAD ', '')}. Newest {kind}messages "
            f"(number. sender | subject | date | account):\n{rows}")


async def read_mail(number: Optional[int] = None, search: str = "") -> str:
    if number is None and not search:
        number = 1
    if number is not None:
        pick = f"set m to message {max(1, int(number))} of inbox"
    else:
        pick = f'''set m to missing value
    set total to count of messages of inbox
    if total > {SCAN} then set total to {SCAN}
    repeat with i from 1 to total
        set c to message i of inbox
        if (subject of c contains {aq(search)}) or (sender of c contains {aq(search)}) then
            set m to c
            exit repeat
        end if
    end repeat
    if m is missing value then return "NOTFOUND"'''
    script = f'''
tell application "Mail"
    {pick}
    set body to content of m
    if (length of body) > 2500 then set body to (text 1 thru 2500 of body) & " ...(cut)"
    return "From: " & (extract name from sender of m) & linefeed & "Subject: " & (subject of m) & linefeed & "Date: " & (date received of m as string) & linefeed & linefeed & body
end tell'''
    code, out = await registry.osa(script, timeout=30)
    if code != 0:
        raise _fail(out)
    if out.strip() == "NOTFOUND":
        raise ToolError(f"No recent mail matches {search}.")
    return out


def _compose(to: str, subject: str, body: str, send: bool) -> str:
    return f'''
tell application "Mail"
    set msg to make new outgoing message with properties {{subject:{aq(subject)}, content:{aq(body)}, visible:{'false' if send else 'true'}}}
    tell msg to make new to recipient at end of to recipients with properties {{address:{aq(to)}}}
    {'send msg' if send else 'activate'}
end tell'''.replace("\\n", "\n")


def _body(text: str) -> str:
    # aq() flattens newlines; keep paragraph breaks readable instead.
    return str(text).replace("\r", "").replace("\n", "  ")


async def draft_mail(to: str, subject: str, body: str) -> str:
    code, out = await registry.osa(_compose(to, subject, _body(body), False), timeout=20)
    if code != 0:
        raise _fail(out)
    return f"A draft to {to} is open in Mail. It has NOT been sent; the user can check it and press send."


async def send_mail(to: str, subject: str, body: str) -> str:
    if "@" not in to:
        raise ToolError("I need a full email address to send to.")
    code, out = await registry.osa(_compose(to, subject, _body(body), True), timeout=30)
    if code != 0:
        raise _fail(out)
    return f"Sent to {to}."


register(Tool("check_mail", "List the newest messages in the Mail app inbox (unread ones by default). account is "
              "optional: part of an account name such as 'Google' or 'iCloud'.",
              schema({"unread_only": {"type": "boolean"}, "limit": {"type": "integer"}, "account": S}),
              "Mail", 1, check_mail, lambda i: "Checked the mail"))
register(Tool("read_mail", "Read one message from the inbox: by its number from check_mail, or the newest one "
              "whose subject or sender contains the search text.",
              schema({"number": {"type": "integer"}, "search": S}), "Mail", 1, read_mail,
              lambda i: f"Read mail {i.get('search') or i.get('number') or 1}"))
register(Tool("draft_mail", "Open a new mail draft in the Mail app, filled in but NOT sent. Use this unless the "
              "user clearly said to send.", schema({"to": S, "subject": S, "body": S}, ["to", "subject", "body"]),
              "Mail", 2, draft_mail, lambda i: f"Drafting mail to {i.get('to', '')}"))
register(Tool("send_mail", "Send an email now from the Mail app. Asks the user first.",
              schema({"to": S, "subject": S, "body": S}, ["to", "subject", "body"]), "Mail", 3, send_mail,
              lambda i: f"Send mail to {i.get('to', '')}: {i.get('subject', '')}"))
