"""Mail tools: read the inbox of the Mac's Mail app, open a draft, send (sending always asks)."""
from __future__ import annotations

import asyncio
import re
import time
from typing import Optional

from jarvis import names
from jarvis.tools import registry
from jarvis.tools.registry import Tool, ToolError, aq, register, schema

S = {"type": "string"}
SCAN = 80            # how far back in the inbox to look
MARK = "\x1f"        # between the fields of one message
_listed: dict[str, tuple[str, float]] = {}   # number -> (Message-ID, when listed): new mail must not shift what "3" means
LISTED_FOR = 3600    # seconds a listed number means that message; later, it is again the place in the inbox
_extra: list[dict] = []           # the mails of the extra accounts last listed to him (X1, X2...)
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
    if total > 0 then
        set rds to read status of messages 1 thru total of inbox
        set snd to sender of messages 1 thru total of inbox
        set subs to subject of messages 1 thru total of inbox
        set dts to date received of messages 1 thru total of inbox
        set accs to name of account of mailbox of messages 1 thru total of inbox
        set ids to message id of messages 1 thru total of inbox
    end if
    repeat with i from 1 to total
        set acc to item i of accs
        if ({'true' if not unread_only else '(item i of rds) is false'}) and ({aq(account)} is "" or acc contains {aq(account)}) then
            set n to n + 1
            set out to out & i & ". " & my clean(extract name from (item i of snd)) & " | " & my clean(item i of subs) & " | " & ((item i of dts) as string) & " | " & acc & "{MARK}" & (item i of ids) & linefeed
            if n ≥ {limit} then exit repeat
        end if
    end repeat
    return "UNREAD " & (unread count of inbox) & linefeed & out
end tell'''
    code, out = await registry.osa(script, timeout=30)
    if code != 0:
        raise _fail(out)
    head, _, rows = out.partition("\n")
    shown = []
    for line in rows.strip().splitlines():
        line, _, mid = line.partition(MARK)
        _remember(line.partition(".")[0], mid)
        shown.append(line)
    rows = "\n".join(shown).strip()
    kind = "unread " if unread_only else ""
    if not rows:
        return f"No {kind}mail found in the newest {SCAN} messages. Unread count: {head.replace('UNREAD ', '')}."
    return (f"Unread count: {head.replace('UNREAD ', '')}. Newest {kind}messages "
            f"(number. sender | subject | date | account):\n{rows}")


def _remember(number: str, message_id: str) -> None:
    number = number.strip()
    if number.isdigit():
        if usable_id(message_id):
            _listed[number] = (message_id.strip(), time.time())
        else:
            _listed.pop(number, None)


def _extra_read(ref: str) -> str:
    row = next((r for r in _extra if r["n"] == ref), None)
    if row is None:
        raise ToolError(f"There is no {ref} in the list. Ask me to check the mail again.")
    return (f"From: {row.get('sender', '')}\nSubject: {row.get('subject', '')}\nDate: {row.get('date', '')}\n"
            f"(account {row.get('account', '')})\n\nOnly the sender, subject and date can be read in this account. "
            "The message itself is in his mail app or on the web.")


async def read_mail(number=None, search: str = "") -> str:
    ref = re.sub(r"\s+", "", str(number)).strip("#.").upper() if number is not None else ""     # "3.", "#3", "u 6"
    if re.fullmatch(r"X\d+", ref):                             # an extra account's mail from mail_attention
        return _extra_read(ref)
    if ref and not search and not re.fullmatch(r"U?\d+", ref):
        raise ToolError(f"I do not know which mail {number} is. Give its number as listed (3, U6 or X2), or words from "
                        "the subject or sender.")
    if re.fullmatch(r"U\d+", ref):                       # "U6": a university mail from mail_attention
        row = await uni_pick(ref)
        if row is None:
            raise ToolError(f"There is no {ref} in the university list. Ask me to check the university mail again.")
        return await uni_read(row)
    number = int(ref) if ref.isdigit() else None
    if number is None and not search:
        number = 1
    known, at = _listed.get(ref, ("", 0.0))                      # (no number at all: the newest, whatever was listed)
    if time.time() - at > LISTED_FOR:
        known = ""
    if known:
        # The number he heard is one certain message. Mail that came since has moved it down the inbox.
        pick = f'''set m to missing value
    try
        set m to message {number} of inbox
        if message id of m is not {aq(known)} then set m to missing value
    end try
    if m is missing value then
        set hits to (messages of inbox whose message id is {aq(known)})
        if (count of hits) is 0 then return "GONE"
        set m to item 1 of hits
    end if'''
    elif number is not None:
        pick = f"set m to message {max(1, number)} of inbox"
    else:
        pick = f'''set m to missing value
    set total to count of messages of inbox
    if total > {SCAN} then set total to {SCAN}
    if total is 0 then return "NOTFOUND"
    set subs to subject of messages 1 thru total of inbox
    set snd to sender of messages 1 thru total of inbox
    repeat with i from 1 to total
        if ((item i of subs) contains {aq(search)}) or ((item i of snd) contains {aq(search)}) then
            set m to message i of inbox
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
    mail_problem = out if code != 0 else ""                      # the Mail app was slow or refused: still try the university inbox
    if code == 0 and out.strip() == "GONE":
        raise ToolError(f"Mail {number} is no longer in the inbox. Ask me to check the mail again.")
    if code == 0 and out.strip() != "NOTFOUND":
        return out
    if search:
        row = await uni_pick(search=search)
        if row is not None:
            return await uni_read(row)
    if mail_problem:
        raise _fail(mail_problem)
    raise ToolError(f"No recent mail matches {search}, in the Mail app or the university inbox.")


def usable_id(message_id: str) -> bool:
    """A Message-ID Mail can find a message by. A mail without the header shows it as "missing value"."""
    mid = (message_id or "").strip()
    return bool(mid) and mid.lower() != "missing value"


async def message_text(message_id: str, limit: int = 2500) -> str:
    """The text of one Mail-app inbox message, found by its Message-ID. "" when it cannot be read."""
    if not usable_id(message_id):
        return ""
    script = f'''
tell application "Mail"
    set m to first message of inbox whose message id is {aq(message_id)}
    set body to content of m
    if (length of body) > {limit} then set body to (text 1 thru {limit} of body) & " ...(cut)"
    return body
end tell'''
    code, out = await registry.osa(script, timeout=30)
    return out.strip() if code == 0 else ""


_ADDRESS = re.compile(r'(?:"[^"]*"\s*|[^,;<>"@]*)<\s*([^<>\s@]+@[^<>\s@]+)\s*>|([^\s<>,;"@]+@[^\s<>,;"@]+)')


def addresses(to: str) -> list[str]:
    """Each address in "a@x.com, Bob <b@y.com> and c@b.com". Empty when a part of it is not an address: a mail must
    not go to only some of the people he named."""
    found = [(a or b).strip(".") for a, b in _ADDRESS.findall(str(to))]
    rest = re.sub(r"\band\b|[\s,;&.]+", "", _ADDRESS.sub(" ", str(to)), flags=re.I)
    return list(dict.fromkeys(found)) if not rest else []


def _compose(to: str, subject: str, body: str, send: bool) -> str:
    people = "\n    ".join(f"tell msg to make new to recipient at end of to recipients with properties {{address:{aq(a)}}}"
                           for a in addresses(to) or [to])        # one recipient each: Mail does not split a list
    return f'''
tell application "Mail"
    set msg to make new outgoing message with properties {{subject:{aq(subject)}, content:{_aqml(body)}, visible:{'false' if send else 'true'}}}
    {people}
    {'send msg' if send else 'activate'}
end tell'''


def _aqml(text: str) -> str:
    """Quote text for AppleScript and keep its line breaks: aq() turns a newline into a space, so each
    line is quoted on its own and the lines are joined with linefeed."""
    lines = str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return "(" + " & linefeed & ".join(aq(x) for x in lines) + ")"


def _body(text: str) -> str:
    return str(text).replace("\r\n", "\n").replace("\r", "\n")


async def _send_script(script: str, timeout: float) -> str:
    """Run a script that sends. Stop cannot call it back once it runs (see names.no_way_back)."""
    async def go() -> str:
        code, out = await registry.osa(script, timeout=timeout)
        if code == 124:
            raise ToolError("Mail was too slow to answer, so I do not know if it was sent. Look in the Sent folder "
                            "before sending it again.")
        if code != 0:
            raise _fail(out)
        if out.strip() == "NONE":
            raise ToolError("The mail to answer is no longer in the inbox, so nothing was sent.")
        return out
    sending = asyncio.ensure_future(go())
    with names.no_way_back(sending):
        return await asyncio.shield(sending)


async def draft_mail(to: str, subject: str, body: str) -> str:
    code, out = await registry.osa(_compose(to, subject, _body(body), False), timeout=20)
    if code != 0:
        raise _fail(out)
    return f"A draft to {to} is open in Mail. It has NOT been sent; the user can check it and press send."


async def send_mail(to: str, subject: str, body: str) -> str:
    people = addresses(to)
    if not people:
        raise ToolError("I need a full email address for each person to send to. Nothing was sent.")
    await _send_script(_compose(to, subject, _body(body), True), 30)
    return f"Sent to {', '.join(people)}."


register(Tool("check_mail", "List the newest messages in the Mail app inbox (unread ones by default). account is "
              "optional: part of an account name such as 'Google' or 'iCloud'.",
              schema({"unread_only": {"type": "boolean"}, "limit": {"type": "integer"}, "account": S}),
              "Mail", 1, check_mail, lambda i: "Checked the mail"))
register(Tool("read_mail", "Read one message in full. number: its number exactly as check_mail or mail_attention listed it: "
              "3, X2 (an extra account: sender, subject and date only) or, for the "
              "university inbox, U6 ( gives sender, subject, date and Gmail's preview line; open_uni_mail opens the whole message). "
              "Neither: the newest. Or search: words from the subject or sender (the Mail app first, then the university inbox). Never use the "
              "browser to read mail, and never open Gmail's print page.",
              schema({"number": S, "search": S}), "Mail", 1, read_mail,
              lambda i: f"Read mail {i.get('search') or i.get('number') or 1}"))
register(Tool("draft_mail", "Open a new mail draft in the Mail app, filled in but NOT sent. Use this unless the "
              "user clearly said to send.", schema({"to": S, "subject": S, "body": S}, ["to", "subject", "body"]),
              "Mail", 2, draft_mail, lambda i: f"Drafting mail to {i.get('to', '')}"))
register(Tool("send_mail", "Send an email now from the Mail app. to: a full address, or several separated by commas. "
              "Asks the user first.",
              schema({"to": S, "subject": S, "body": S}, ["to", "subject", "body"]), "Mail", 3, send_mail,
              lambda i: f"Send mail to {i.get('to', '')}: {i.get('subject', '')}. It says: {names.short(i.get('body', ''))}"))


async def open_gmail(account: str = "") -> str:
    """Gmail on the web, in the browser, on the Google account he names."""
    from jarvis import memory
    from jarvis.tools import screen
    account = str(account or "").strip()
    from jarvis import config as _cfg
    if account.lower() in ("university", "uni", "college", "campus", "student", "student mail") and _cfg.UNI_MAIL:
        account = _cfg.UNI_MAIL                         # his university Google address, from .env
    email = account if re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]+", account, re.I) else ""
    if account and not email:                         # a name: an address he told me to remember?
        for fact in memory.facts():                # every note, not only the ones for this request
            m = re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", fact)
            if m and account.lower() in fact.lower():
                email = m.group(0).rstrip(".")     # not the full stop of the note's sentence
                break
    if email:
        from jarvis.tabs import open_page
        await open_page("https://mail.google.com/mail/u/?authuser=" + email)
        return f"Opened Gmail on {email}."
    if not account:
        from jarvis.tabs import open_page
        await open_page("https://mail.google.com/mail/")
        return "Opened Gmail in the browser."
    # Only a name is known: open Google's account chooser and pick the row with that name on it.
    from jarvis.tabs import open_page
    await open_page("https://accounts.google.com/AccountChooser?continue=https://mail.google.com/mail/")
    for wait in (3.0, 2.5):
        await asyncio.sleep(wait)
        hit = await screen.find_text(account)
        if hit:
            await asyncio.to_thread(screen._click, hit[0], hit[1])
            return f"Opened Gmail and chose the account {hit[2] or account}."
    return (f"Gmail's account list is open in the browser, but I cannot see an account called {account} on it. "
            "He can click the right one, or tell me its email address so I remember it.")


register(Tool("open_gmail", "Open Gmail on the web in the browser, on a chosen Google account: give the account's "
              "name or email address (empty = the current one). Use this when he says Gmail, Google mail, another "
              "mail id, or 'switch account'. The check_mail tool only reads the Mail app.",
              schema({"account": S}), "Mail", 1, open_gmail, lambda i: f"Opening Gmail {i.get('account', '')}".strip()))


# ---------------------------------------------------------------------------------------------
# Mail that needs him. Counted by rule, on this Mac, so it is the same on every brain and no
# mail text has to be sent anywhere to decide it.
FRESH, FRESH_UNI = 10, 30                       # days a message stays "needs attention"
_URGENT = ("urgent", "action required", "action needed", "immediately", "important", "deadline", "last date",
           "last day", "due ", "overdue", "reminder", "exam", "quiz", "assignment", "submission", "submit",
           "registration", "register", "fee", "fees", "payment", "result", "grade", "marks", "attendance",
           "hall ticket", "timetable", "time table", "schedule", "reschedul", "interview", "placement",
           "internship", "scholarship", "security alert", "verify", "password", "sign-in", "suspended",
           "expire", "invoice", "otp", "meeting", "invitation", "invite", "circular", "notice")
_NOISE = ("% off", "sale", "offer", "deal", "newsletter", "unsubscribe", "new styles", "watch now", "is back",
          "line-up", "lineup", "just for you", "recommended", "webinar", "discount", "free trial", "upgrade to",
          "apply now", "is hiring", "new internships", "career challenge", "festive")
_BULK = ("crunchyroll", "canva", "pinterest", "insideapple", "openai.com", "youtube", "spotify", "netflix",
         "linkedin", "quora", "medium.com", "substack", "bosscoder", "internshala", "unstop", "techfest",
         "coursera", "udemy", "naukri", "hackerrank", "geeksforgeeks")


# Words that also count in their other forms ("examination", "expired", "invited"). Every other word matches as
# itself or with a plural s, so "fee" is not found in "feedback" nor "exam" in "example".
_FORMS = {"exam": r"exam(?:s|ination|inations)?", "expire": r"expir(?:e|es|ed|y|ing)", "grade": r"grade[sd]?",
          "submit": r"submi(?:t|ts|tted|tting|ssion|ssions)", "register": r"register(?:s|ed|ing)?",
          "invite": r"invit(?:e|es|ed|ing|ation|ations)", "schedule": r"schedul(?:e|es|ed|ing)",
          "reschedul": r"reschedul\w*", "urgent": r"urgent(?:ly)?", "quiz": r"quiz(?:zes)?", "marks": r"marks(?:heets?)?", "important": r"important(?:ly)?",
          "interview": r"interview(?:s|ed|ing)?", "verify": r"verif(?:y|ies|ied|ying|ication)", "suspended": r"suspend(?:ed|s)?", "deadline": r"deadlines?",
          # noise words in their other forms too: "discounted", "offering", "sales"
          "discount": r"discount(?:s|ed|ing)?", "offer": r"offer(?:s|ed|ing)?", "deal": r"deals?",
          "sale": r"sales?", "webinar": r"webinars?"}


def _hits(words: tuple, text: str) -> list[str]:
    """The listed words found in text as whole words, each place counted once ("fees" is not also counted as
    "fee"). Reported in the order they appear."""
    import re
    taken: list[tuple[int, int]] = []
    found: list[tuple[int, str]] = []
    for w in sorted({x.strip() for x in words}, key=len, reverse=True):
        body = _FORMS.get(w) or (re.escape(w) + ("s?" if w[-1].isalnum() else ""))
        pat = ("(?<!\\w)" if w[0].isalnum() else "") + body + ("(?!\\w)" if w[-1].isalnum() else "")
        for m in re.finditer(pat, text):
            if not any(m.start() < b and a < m.end() for a, b in taken):
                taken.append(m.span())
                if w not in (f for _, f in found):
                    found.append((m.start(), w))
    return [w for _, w in sorted(found)]


def uni_domains() -> list[str]:
    from jarvis import config
    return [d.strip().lower() for d in config.UNI_DOMAINS if d.strip()]


def judge(sender: str, address: str, subject: str, to_uni: bool = False) -> tuple[int, str]:
    """How much one message needs him: (score, why). 2 and up is worth telling him about."""
    addr, subj = address.lower(), subject.lower()
    uni = to_uni or any(addr.endswith("@" + d) or addr.endswith("." + d) for d in uni_domains())
    hits = _hits(_URGENT, subj)
    score = (2 if uni else 0) + min(3, len(hits)) * 2
    if any(b in addr for b in _BULK) or _hits(_NOISE, subj):
        score -= 4
    why = ("university" if uni else "") + (", " if uni and hits else "") + (", ".join(hits[:2]) if hits else "")
    return score, why


async def mailapp_rows(scan: int = SCAN, everything: bool = False) -> list[dict]:
    """Every unread message in the newest part of the Mail app inbox, as plain fields. everything: the read ones too, each
    with "at" (when it came, epoch seconds) and "replied" (Mail's own mark that he answered it).
    Asked for in bulk: one question per field for the whole range, not one per message."""
    from email.utils import parseaddr
    more = ("""set reps to was replied to of messages 1 thru total of inbox
    set secs to {}
    repeat with d in dts
        set end of secs to (nowD - (contents of d)) as integer
    end repeat""", " & RS & (reps as string) & RS & (secs as string)") if everything else ("", "")
    script = f'''
tell application "Mail"
    set US to (ASCII character 31)
    set RS to (ASCII character 30)
    set acc to {{}}
    repeat with a in accounts
        set end of acc to (name of a) & "=" & ((email addresses of a) as string)
    end repeat
    set total to count of messages of inbox
    if total > {scan} then set total to {scan}
    if total is 0 then return ""
    set rs_ to read status of messages 1 thru total of inbox
    set ids to message id of messages 1 thru total of inbox
    set subs to subject of messages 1 thru total of inbox
    set snd to sender of messages 1 thru total of inbox
    set dts to date received of messages 1 thru total of inbox
    set accs to name of account of mailbox of messages 1 thru total of inbox
    set ages to {{}}
    set shown to {{}}
    set nowD to current date
    repeat with d in dts
        set end of ages to ((nowD - (contents of d)) div 86400)
        set end of shown to ((contents of d) as string)
    end repeat
    {more[0]}
    set AppleScript's text item delimiters to US
    set out to (acc as string) & RS & (rs_ as string) & RS & (ids as string) & RS & (subs as string) & RS & (snd as string) & RS & (shown as string) & RS & (accs as string) & RS & (ages as string){more[1]}
    set AppleScript's text item delimiters to ""
    return out
end tell'''
    code, out = await registry.osa(script, timeout=40)
    if code != 0:
        raise _fail(out)
    parts = [p.split("\x1f") for p in out.rstrip("\n").split("\x1e")]
    if len(parts) < 8:
        return []
    head, read, ids, subs, snd, shown, accs, ages = parts[:8]
    reps, secs = parts[8:10] if everything and len(parts) >= 10 else ([], [])
    uni_accounts = {a.split("=")[0] for a in head if any(d in a.lower() for d in uni_domains())}
    rows = []
    for k in range(min(len(read), len(ids), len(subs), len(snd), len(shown), len(accs), len(ages))):
        if read[k].strip().lower() != "false" and not everything:
            continue
        name, address = parseaddr(" ".join(snd[k].split()))
        subject = " ".join(subs[k].split())
        score, why = judge(name, address, subject, to_uni=accs[k] in uni_accounts)
        days = int(ages[k]) if ages[k].strip().lstrip("-").isdigit() else 0
        if days > (FRESH_UNI if "university" in why or accs[k] in uni_accounts else FRESH):
            score = min(score, 1)                    # old news: listed as unread, not as needing him
        rows.append({"n": str(k + 1), "id": ids[k], "source": "mailapp", "sender": name or address, "address": address, "subject": subject,
                     "date": shown[k], "account": accs[k], "uni": accs[k] in uni_accounts or "university" in why,
                     "score": score, "why": why})
        if everything:
            try:
                rows[-1].update(at=time.time() - float(secs[k]), replied=reps[k].strip().lower() == "true")
            except (IndexError, ValueError):
                pass                                 # not known: no "at", so nothing is claimed about it
    return rows


uni_note = ""            # why the university inbox could not be read, if it could not
uni_total = 0            # unread in the university inbox, as Gmail counts it


async def _running(app: str) -> bool:
    code, _ = await registry.sh(["pgrep", "-x", app], 5)
    return code == 0


def parse_feed(xml: str, now=None) -> tuple[int, list[dict]]:
    """Gmail's own list of unread mail (its Atom feed) as rows like the Mail app ones."""
    import datetime as dt
    import html as _html
    import re
    now = now or dt.datetime.now(dt.timezone.utc)
    total = re.search(r"<fullcount>(\d+)</fullcount>", xml)

    def tag(block: str, name: str) -> str:
        m = re.search(rf"(?s)<{name}>(.*?)</{name}>", block)
        return _html.unescape(m.group(1)).strip() if m else ""

    rows = []
    for k, e in enumerate(re.findall(r"(?s)<entry>(.*?)</entry>", xml), 1):
        when = tag(e, "issued") or tag(e, "modified")
        try:
            t = dt.datetime.fromisoformat(when.replace("Z", "+00:00"))
            days, shown, at = (now - t).days, t.astimezone().strftime("%A, %d %B %Y at %H:%M"), t.timestamp()
        except Exception:
            days, shown, at = 0, when, None
        subject, sender, address = tag(e, "title"), tag(e, "name"), tag(e, "email")
        # In the university inbox, only mail FROM the university counts by itself. The rest of what
        # lands there (job sites, contests, shops) has to earn its place like any other mail.
        score, why = judge(sender, address, subject)
        if days > FRESH_UNI:
            score = min(score, 1)
        rows.append({"n": f"U{k}", "id": tag(e, "id") or f"{address}|{subject}|{when}", "sender": sender or address,
                     "address": address, "subject": subject or "(no subject)", "date": shown,
                     "account": "University", "uni": True, "score": score, "why": why or "university",
                     "summary": tag(e, "summary")[:400], "at": at})
    return (int(total.group(1)) if total else len(rows)), rows


_uni_cache: list[dict] = []          # the university mails last listed: "U6" in a later question means row 6 of this list


def thread_hex(row_id: str) -> str:
    """Gmail's own id for the message in hex: the feed gives it in decimal after the last colon."""
    import re
    m = re.search(r"(\d{6,})\s*$", row_id or "")
    return format(int(m.group(1)), "x") if m else ""


def uni_link(row: dict) -> str:
    """The address of this message in Gmail on the university account (the normal page: nothing is printed)."""
    from jarvis import config
    th = thread_hex(row.get("id", ""))
    return f"https://mail.google.com/mail/u/{config.UNI_MAIL}/#all/{th}" if th and config.UNI_MAIL else ""


async def uni_read(row: dict) -> str:
    """A university mail as far as Gmail's feed tells it: who, subject, when, and the first lines. The whole message is
    not read here (Gmail's only plain page for that is the print page, which pops up Safari's print dialog), so the answer
    says so and offers to open it."""
    preview = " ".join(str(row.get("summary", "")).split())
    return (f"From: {row.get('sender', '')}\nSubject: {row.get('subject', '')}\nDate: {row.get('date', '')}\n"
            f"(university inbox, {row.get('n', '')})\n\nPreview: {preview or '(Gmail gave no preview)'}\n\n"
            "That is all Gmail shows in its list. The whole message is in Gmail on the university account: "
            "call open_uni_mail with this number and it opens there for him to read.")


async def open_uni_mail(number: str = "") -> str:
    """Open one university mail in Safari/the browser, on the university account, at that message."""
    row = await uni_pick(number)
    if row is None:
        raise ToolError(f"There is no {str(number).upper() or 'such message'} in the university list. Ask me to check the university mail again.")
    url = uni_link(row)
    if not url:
        raise ToolError("I cannot tell which university message that is.")
    from jarvis.tabs import open_page
    await open_page(url)
    return f"Opened {row['n']} on the university Gmail: {row['subject'][:70]}."


register(Tool("open_uni_mail", "Open one university mail in the browser, on the university Gmail account, at that message. "
              "number is its U number from mail_attention, like U6.",
              schema({"number": S}, ["number"]), "Mail", 1, open_uni_mail, lambda i: f"Opening university mail {i.get('number', '')}"))


async def uni_pick(ref: str = "", search: str = "") -> dict | None:
    """The university row meant by "U6" or by words in its subject or sender; None if there is none."""
    if not _uni_cache:
        _uni_cache[:] = await uni_rows()
    m = re.fullmatch(r"\s*[Uu]\s*(\d+)\s*", str(ref or ""))
    if m:
        for r in _uni_cache:
            if r["n"] == f"U{int(m.group(1))}":
                return r
        return None
    words = [w for w in (search or "").lower().split() if len(w) > 1]
    if words:
        for r in _uni_cache:
            hay = f"{r['subject']} {r['sender']} {r['address']}".lower()
            if all(w in hay for w in words):
                return r
    return None


async def uni_rows() -> list[dict]:
    """Unread mail of the university Google account, read where he is already signed in to it:
    a Safari tab is opened on Gmail's unread feed, read, and closed again. Nothing is clicked."""
    global uni_note, uni_total
    from jarvis import config
    uni_note, uni_total = "", 0
    if not config.UNI_MAIL:
        return []
    if not await _running("Safari"):
        uni_note = "Safari is not open, so the university inbox was not read."
        return []
    url = f"https://mail.google.com/mail/u/{config.UNI_MAIL}/feed/atom"
    script = f'''
tell application "Safari"
    if (count of windows) is 0 then make new document
    set w to front window
    set keep to current tab of w
    set t to make new tab at end of tabs of w with properties {{URL:{aq(url)}}}
    set src to ""
    repeat 30 times
        delay 0.5
        try
            set src to source of t
            if src contains "</feed>" or src contains "</html>" then exit repeat
        end try
    end repeat
    try
        close t
    end try
    try
        set current tab of w to keep
    end try
    return src
end tell'''
    code, out = await registry.osa(script, timeout=40)
    if code != 0:
        uni_note = "Safari did not let me read the university inbox." + (
            " Allow it in System Settings, Privacy and Security, Automation." if "-1743" in out else "")
        return []
    if "<feed" not in out:
        uni_note = f"Safari is not signed in to {config.UNI_MAIL}, so the university inbox was not read."
        return []
    uni_total, rows = parse_feed(out)
    return rows            # (not remembered here: the background checks read it too, and "U1" is what he was last told)


async def unread_rows(quiet: bool = False) -> list[dict]:
    """Unread mail from everywhere Jarvis can see: the Mail app and the university inbox.
    quiet: for the background check, which must never start an app that is not running."""
    rows, errors = [], []
    if not quiet or await _running("Mail"):
        try:
            rows += await mailapp_rows()
        except ToolError as e:
            errors.append(e)
    try:
        rows += await uni_rows()
    except ToolError as e:
        errors.append(e)
    try:
        from jarvis import emailaccounts
        rows += await emailaccounts.rows()          # extra accounts read with an app password
    except Exception:
        pass
    if not rows and errors:
        raise errors[0]
    return rows


def attention_text(rows: list[dict]) -> str:
    need = sorted([r for r in rows if r["score"] >= 2], key=lambda r: -r["score"])
    from_uni = [r for r in need if "university" in r["why"]]
    inbox = [r for r in rows if r["uni"]]
    lines = [f"Unread: {len(rows)}. Needing attention: {len(need) or 'none'}. From the university: {len(from_uni) or 'none'}."]
    for r in need[:8]:
        lines.append(f"{r['n']}. {r['sender']} | {r['subject'][:150]} | {r['date']} | why: {r['why'] or 'looks important'}")
    rest = [r for r in inbox if r not in need]
    if rest:
        # Not important: counted, never read out. Nobody wants the newsletters and promotions read to them.
        lines.append(f"{len(rest)} more unread from the university are not important (newsletters, promotions, "
                     "spam-like). Say so briefly; do not read them out.")
    if uni_total:
        lines.append(f"(The university inbox has {uni_total} unread in all; the newest {len(inbox)} were looked at.)")
    if uni_note:
        lines.append(f"({uni_note})")
    return "\n".join(lines)


async def mail_attention() -> str:
    rows = await unread_rows()
    # The numbers he is told now are the ones he means next. Only this list sets them, never a background check.
    uni = [r for r in rows if r["n"].startswith("U")]
    if uni or not uni_note:
        _uni_cache[:] = uni
    _extra[:] = [r for r in rows if r["n"].startswith("X")]
    for r in rows:
        _remember(r["n"], r.get("id") or "")
    return attention_text(rows)


register(Tool("mail_attention", "Which unread mail needs him: university mail, deadlines, exams, fees, security "
              "alerts and the like, picked out from the newsletters. Use for 'anything important in my mail', "
              "'any uni mail', 'what needs my attention', 'university updates'.", schema(), "Mail", 1, mail_attention,
              lambda i: "Checked mail for what needs attention"))


# ---------------------------------------------------------------- reply and trash

_ANSWERS = '''
on answers(m)
    try
        tell application "Mail" to return (reply to of m) as string
    end try
    return ""
end answers
'''


def _address(who: str) -> str:
    """The address in "Sam Rao <sam@example.com>", in small letters; empty when there is none."""
    from email.utils import parseaddr
    addr = parseaddr(who)[1].strip().lower()
    return addr if "@" in addr else ""


def _elsewhere(reply_to: str, sender: str) -> str:
    """The address(es) an answer goes to, when that is not simply the sender: a mail can ask for its answers to be sent
    to anybody (Reply-To), and Mail does so. Empty when it is the sender."""
    from email.utils import getaddresses
    to = [a.strip() for _, a in getaddresses([" ".join(str(reply_to or "").split())]) if "@" in a]
    return ", ".join(to) if any(a.lower() != _address(sender) for a in to) else ""


async def answers_to(sender: str, subject: str, message_id: str) -> str:
    """For a question about a reply that was written earlier: where the answer to that mail goes, if not to the sender."""
    if not usable_id(message_id):
        return (await _find_mail(sender, subject))["reply_to"]
    code, out = await registry.osa(_ANSWERS + f'''
tell application "Mail"
    set hits to (messages of inbox whose {_by_id(message_id, sender)})
    if (count of hits) is 0 then return ""
    return "TO " & my answers(item 1 of hits)
end tell''', timeout=30)
    return _elsewhere(out[3:], sender) if code == 0 and out.startswith("TO ") else ""


def _by_id(message_id: str, sender: str) -> str:
    """The very mail, for a script. An id is only text the sender chose, and somebody can copy the id of another mail he
    got; so the sender must be right as well."""
    addr = _address(sender)
    return f"message id is {aq(message_id)}" + (f" and sender contains {aq(addr)}" if addr else "")


async def _find_mail(sender: str, subject: str) -> dict:
    """The one inbox mail meant by who it is from and words in its subject: {sender, subject, id, reply_to}. The newest when that
    person wrote several. Two people who fit (Sam and Sam Reddy) are a question, and Samsung is never taken for Sam."""
    sender, subject = sender.strip(), subject.strip()
    cond = ([f"sender contains {aq(sender)}"] if sender else []) + ([f"subject contains {aq(subject)}"] if subject else [])
    if not cond:
        raise ToolError("Tell me who the mail is from or what it is about.")
    code, out = await registry.osa(_ANSWERS + f'''
tell application "Mail"
    set hits to (messages of inbox whose {" and ".join(cond)})
    if (count of hits) is 0 then return "NONE"
    set out to ""
    set n to 0
    repeat with m in hits
        set n to n + 1
        if n > 40 then exit repeat
        set out to out & (subject of m) & "{MARK}" & (sender of m) & "{MARK}" & (message id of m) & "{MARK}" & my answers(m) & (ASCII character 30)
    end repeat
    return out
end tell''', timeout=40)
    if code != 0:
        raise _fail(out)
    if out.strip() == "NONE":
        raise ToolError("I cannot find that mail in the inbox. Check the sender or the subject words.")
    from email.utils import parseaddr
    rows = []
    for r in out.split("\x1e"):
        if MARK in r:
            subj, who, mid, back = (r.strip("\r\n").split(MARK) + ["", "", ""])[:4]
            name, addr = parseaddr(who)
            rows.append({"subject": subj.strip(), "sender": who.strip(), "id": mid.strip(), "name": name,
                         "address": (addr or who).strip().lower(), "reply_to": _elsewhere(back, who)})
    fits = [r for r in rows if not sender or names.within(sender, r["sender"])]
    if sender and len({r["address"] for r in fits}) > 1:             # his full name or address over a longer one
        fits = [r for r in fits if names.same(sender, r["name"]) or sender.lower() == r["address"]] or fits
    people = list(dict.fromkeys(r["sender"] for r in {r["address"]: r for r in reversed(fits or rows)}.values()))
    if not fits:
        raise ToolError(f"No mail in the inbox is from {sender}. The closest is from {', '.join(people[:4])}. "
                        "If he meant that one, use that full name.")
    if len(people) > 1:
        raise ToolError(f"More than one person fits: {', '.join(people[:5])}. Ask him which, then use the full address.")
    return fits[0]


async def _reply(sender: str, subject: str, body: str, send: bool, message_id: str = "") -> str:
    if not body.strip():
        raise ToolError("What should the reply say?")
    mid = message_id.strip()
    # The exact message when a drafted reply knows it: no guessing. If Mail no longer has it, the reply is not
    # sent to another mail with the same sender and subject. Sender and subject only when there is no id.
    if not usable_id(mid):
        hit = await _find_mail(sender, subject)
        mid, sender, subject = hit["id"], hit["sender"], hit["subject"]
    cond = _by_id(mid, sender) if usable_id(mid) else f"sender contains {aq(sender)} and subject contains {aq(subject)}"
    script = f'''
tell application "Mail"
    set hits to (messages of inbox whose {cond})
    if (count of hits) is 0 then return "NONE"
    set m to item 1 of hits
    set r to reply m opening window {"false" if send else "true"}
    set content of r to {_aqml(_body(body))} & linefeed & linefeed & (content of r)
    {"send r" if send else "activate"}
    return (subject of m) & "{MARK}" & (sender of m)
end tell'''
    if send:
        out = await _send_script(script, 40)
    else:
        code, out = await registry.osa(script, timeout=40)
        if code != 0:
            raise _fail(out)
        if out.strip() == "NONE":
            raise ToolError("That mail is no longer in the inbox.")
    subj, _, who = out.partition(MARK)
    if send:
        return f"Reply sent to {who.strip() or 'them'}, about: {subj.strip()}."
    return f"A reply to {who.strip() or 'them'} about {subj.strip()} is open in Mail. It has NOT been sent."


async def draft_reply(sender: str = "", subject: str = "", body: str = "") -> str:
    return await _reply(sender, subject, body, send=False)


async def send_reply(sender: str = "", subject: str = "", body: str = "", message_id: str = "") -> str:
    return await _reply(sender, subject, body, send=True, message_id=message_id)


async def trash_mail(sender: str = "", subject: str = "", message_id: str = "") -> str:
    """Move the newest matching inbox message to the Trash. Nothing is erased: Trash keeps it."""
    mid = message_id.strip()
    if not usable_id(mid):
        hit = await _find_mail(sender, subject)
        mid, sender, subject = hit["id"], hit["sender"], hit["subject"]
    cond = _by_id(mid, sender) if usable_id(mid) else f"sender contains {aq(sender)} and subject contains {aq(subject)}"
    script = f'''
tell application "Mail"
    set hits to (messages of inbox whose {cond})
    if (count of hits) is 0 then return "NONE"
    set m to item 1 of hits
    set s to subject of m
    set w to sender of m
    delete m
    return s & "{MARK}" & w
end tell'''
    code, out = await registry.osa(script, timeout=40)
    if code != 0:
        raise _fail(out)
    if out.strip() == "NONE":
        raise ToolError("I cannot find that mail in the inbox.")
    subj, _, who = out.partition(MARK)
    return f"Moved to Trash: {subj.strip()}, from {who.strip()}. It can still be restored from Trash."


async def resolve_mail(inp: dict) -> dict:
    """Before the permission question: find the mail, so the question shows its real sender and subject and the yes is
    for that very message."""
    if usable_id(str(inp.get("message_id") or "")):
        return inp
    hit = await _find_mail(str(inp.get("sender") or ""), str(inp.get("subject") or ""))
    registry.gate()["reply_to"] = hit["reply_to"]
    return {**inp, "sender": hit["sender"], "subject": hit["subject"], "message_id": hit["id"]}


def _which(i: dict) -> str:
    who, what = str(i.get("sender") or ""), names.short(i.get("subject") or "", 90)
    return f"{who}, about: {what}" if who and what else who or what


def goes_to() -> str:
    """For the question about a reply: ", but the answer goes to X" when that is not the sender."""
    to = registry.gate().get("reply_to", "")
    return f" (the answer goes to another address: {to})" if to else ""


register(Tool("draft_reply", "Open a reply to a mail in the Mail app, filled in but NOT sent. Find the mail by who it "
              "is from and/or words in its subject.", schema({"sender": S, "subject": S, "body": S}, ["body"]),
              "Mail", 2, draft_reply, lambda i: f"Drafting a reply to {i.get('sender', '') or i.get('subject', '')}"))
register(Tool("send_reply", "Send a reply to a mail now. Asks the user first. Find the mail by sender and/or subject.",
              schema({"sender": S, "subject": S, "body": S}, ["body"]), "Mail", 3, send_reply,
              lambda i: f"Send a reply to {_which(i)}{goes_to()}: {names.short(i.get('body', ''))}")).resolve = resolve_mail
register(Tool("trash_mail", "Move a mail to the Trash (restorable). Asks the user first. Find it by sender and/or subject.",
              schema({"sender": S, "subject": S}, []), "Mail", 3, trash_mail,
              lambda i: f"Move to Trash: {_which(i)}")).resolve = resolve_mail
