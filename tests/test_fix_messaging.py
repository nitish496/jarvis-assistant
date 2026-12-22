"""Messages, mail, away mode and the phone link: a message goes to the person named, once, and says what happened.
No real app, account, server or model is used."""
import asyncio
import datetime as dt
import json
import sqlite3
import ssl
import sys
import time
import types

import pytest

from jarvis import away, emailaccounts, names, phone
from jarvis.core import hub
from jarvis.tools import apps, inbox, mail, personal, registry, screen, whatsapp
from jarvis.tools.registry import REGISTRY, ToolError


def run(c):
    return asyncio.run(c)


_real_sleep = asyncio.sleep


def _quick(monkeypatch):
    async def nap(s=0, *a):
        await _real_sleep(min(s, 0.001))
    monkeypatch.setattr(asyncio, "sleep", nap)


# ---------------------------------------------------------------- names
def test_names_match_by_whole_words():
    assert names.within("ann", "Ann Smith") and not names.within("Ann", "Joanna") and not names.within("Ann", "Anna")
    assert names.same("mom", "Mom ❤️") and not names.same("Family", "Family Doctor")
    assert names.within("రవి", "రవి కుమార్") and not names.within("రవ", "రవి")       # a vowel sign is part of the word
    assert "(20 more characters)" in names.short("x" * 100) and names.short("hi") == "hi"


# ---------------------------------------------------------------- T1: which WhatsApp chat
P = "@s.whatsapp.net"


@pytest.fixture
def wa_db(tmp_path, monkeypatch):
    db = tmp_path / "wa.sqlite"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE ZWACHATSESSION (ZPARTNERNAME TEXT, ZCONTACTJID TEXT, ZREMOVED INTEGER, ZLASTMESSAGEDATE REAL)")
    rows = [("Family", "1@g.us"), ("Family Doctor", "9111" + P), ("Joanna", "9222" + P), ("Ravi", "913333" + P),
            ("Ravi", "914444" + P), ("Sam", "9555" + P), ("Sam Reddy", "9666" + P), ("Maya Rao", "9777" + P),
            ("Kiran", "77@lid"), ("Kiran", "9888" + P)]
    con.executemany("INSERT INTO ZWACHATSESSION VALUES (?, ?, 0, ?)", [(n, j, i) for i, (n, j) in enumerate(rows)])
    con.commit()
    con.close()
    monkeypatch.setattr(inbox, "WA_DB", db)
    return db


def test_a_group_by_its_name_is_not_a_contact_with_a_longer_one(wa_db):
    assert whatsapp.find_chat("Family").jid == "1@g.us" and whatsapp.find_contact("Family") is None


def test_a_name_inside_another_name_is_not_a_match(wa_db):
    assert whatsapp.find_contact("Ann") is None


def test_two_contacts_with_the_same_name_are_asked_about(wa_db):
    with pytest.raises(ToolError, match="number ending 3333.*number ending 4444|number ending 4444.*number ending 3333"):
        whatsapp.find_contact("Ravi")
    assert whatsapp.find_contact("Ravi (number ending 3333)") == ("Ravi", "913333")     # as the question lists it


def test_exact_wins_one_partial_is_taken_and_a_hidden_number_twin_is_no_question(wa_db):
    assert whatsapp.find_contact("sam") == ("Sam", "9555")
    assert whatsapp.find_contact("maya") == ("Maya Rao", "9777")
    assert whatsapp.find_contact("Kiran") == ("Kiran", "9888")
    assert whatsapp.find_chat("family (group)").jid == "1@g.us"


def test_the_question_names_the_chat_it_would_really_go_to(wa_db):
    t = REGISTRY["whatsapp_send"]
    assert t.describe({"to": "maya", "text": "hi"}) == "WhatsApp Maya Rao: hi"
    assert t.describe({"to": "Family", "text": "hi"}) == "WhatsApp Family (group): hi"
    assert run(t.resolve({"to": "maya", "text": "hi"})) == {"to": "Maya Rao", "text": "hi", "jid": "9777" + P}
    with pytest.raises(ToolError):
        run(t.resolve({"to": "Ravi", "text": "hi"}))
    assert "more characters" in t.describe({"to": "maya", "text": "x" * 200})


class WhatsAppScreen:
    """A WhatsApp window that behaves: chats open by link or by a click in the list, the box holds text, Return sends."""

    def __init__(self, monkeypatch, open_chat="Old chat", draft="", copies=True, opens=None):
        self.chat, self.box, self.copies, self.opens = open_chat, draft, copies, opens
        self.sent, self.clip, self.selected, self.links, self.keys, self.regions = [], b"his", False, [], [], []
        self.lines, self.clicks, self.enter_sends = [], [], True
        monkeypatch.setattr(registry, "osa", self.osa)
        monkeypatch.setattr(registry, "sh", self.sh)
        monkeypatch.setattr(apps, "_clip_get", self.get)
        monkeypatch.setattr(apps, "_clip_set", self.set)
        monkeypatch.setattr(screen, "find_text", self.find)
        monkeypatch.setattr(screen, "_click", lambda *a: self.clicks.append(a))
        _quick(monkeypatch)

    async def get(self):
        return self.clip

    async def set(self, data):
        self.clip = data

    async def sh(self, args, timeout=0):
        if "send?phone=" in args[-1]:
            self.links.append(args[-1].split("=")[-1])
            self.chat = (self.opens or {}).get(self.links[-1], self.chat)
        return 0, ""

    async def osa(self, s, timeout=0):
        if "position, size" in s:
            return 0, "0, 0, 1000, 800"
        if "count of windows" in s:
            return 0, "1"
        if "whose frontmost" in s:
            return 0, "WhatsApp"
        self.keys.append(s)
        if 'keystroke "a"' in s:
            self.selected = True
        elif 'keystroke "c"' in s:
            if self.copies and self.box:
                self.clip = self.box.encode()
        elif 'keystroke "v"' in s:
            self.box = ("" if self.selected else self.box) + self.clip.decode()
            self.selected = False
        elif "key code 51" in s:
            self.box, self.selected = "" if self.selected else self.box[:-1], False
        elif "key code 36" in s and self.enter_sends:
            self.sent.append((self.chat, self.box))
            self.box = ""
        return 0, ""

    async def find(self, text, region=None, last=False, below=0.0, fits=None):
        self.regions.append((text, region))
        if region and region[3] == 75:
            return (400, 30, self.chat) if text.lower() in self.chat.lower() else None
        hits = [h for h in self.lines + [(700, 770 - 16 * i, ln) for i, ln in enumerate(reversed(self.box.split("\n")))]
                if text.lower() in h[2].lower() and h[1] >= below and (fits is None or fits(h[2]))
                and (not region or region[0] <= h[0] <= region[0] + region[2])]
        return (max(hits, key=lambda h: h[1]) if last else hits[0]) if hits else None


def test_a_chat_with_a_longer_name_that_opens_is_refused(wa_db, monkeypatch):
    s = WhatsAppScreen(monkeypatch, open_chat="Family Doctor")
    s.lines = [(100, 300, "Family Doctor")]                       # the search shows only the contact
    with pytest.raises(ToolError, match="Nothing was sent"):
        run(whatsapp.whatsapp_send("Family", "secret"))
    assert s.sent == [] and s.box == ""


def test_twins_are_not_told_apart_by_a_header_that_was_already_there(wa_db, monkeypatch):
    s = WhatsAppScreen(monkeypatch, open_chat="Ravi")
    with pytest.raises(ToolError, match="cannot tell them apart"):
        run(whatsapp.whatsapp_send("Ravi", "hi", jid="913333" + P))
    assert s.sent == [] and s.links == []
    s = WhatsAppScreen(monkeypatch, opens={"913333": "Ravi"})
    assert run(whatsapp.whatsapp_send("Ravi", "hi", jid="913333" + P)) == "Sent to Ravi on WhatsApp."
    assert s.links == ["913333"] and s.sent == [("Ravi", "hi")]


# ---------------------------------------------------------------- T11, T12: the message box
@pytest.mark.parametrize("copies", [True, False])
def test_line_breaks_and_long_texts_are_sent(wa_db, monkeypatch, copies):
    s = WhatsAppScreen(monkeypatch, opens={"9555": "Sam"}, copies=copies)
    for text in ("Hi\nare you coming today?", "\n".join(f"point number {i} of the plan" for i in range(9))):
        assert run(whatsapp.whatsapp_send("Sam", text)).startswith("Sent to Sam")
        assert s.sent[-1] == ("Sam", text) and s.clip == b"his"          # his clipboard is given back


def test_a_leftover_draft_is_not_sent_along_and_is_told(wa_db, monkeypatch):
    s = WhatsAppScreen(monkeypatch, opens={"9555": "Sam"}, draft="old unsent draft")
    out = run(whatsapp.whatsapp_send("Sam", "see you there"))
    assert s.sent == [("Sam", "see you there")] and "old unsent draft" in out


def test_a_failed_landing_leaves_the_box_as_it_was(wa_db, monkeypatch):
    s = WhatsAppScreen(monkeypatch, opens={"9555": "Sam"}, draft="mine")

    async def no(text):
        return False
    monkeypatch.setattr(whatsapp, "_landed", no)
    with pytest.raises(ToolError, match="did not send"):
        run(whatsapp.whatsapp_send("Sam", "hello"))
    assert s.box == "mine" and s.sent == []


def test_return_that_did_not_send_is_not_reported_as_sent(wa_db, monkeypatch):
    s = WhatsAppScreen(monkeypatch, opens={"9555": "Sam"})
    s.enter_sends = False
    with pytest.raises(ToolError, match="did not send it"):
        run(whatsapp.whatsapp_send("Sam", "hello"))


# ---------------------------------------------------------------- T13: deleting
def test_delete_looks_only_at_his_own_messages(wa_db, monkeypatch):
    s = WhatsAppScreen(monkeypatch, opens={"9555": "Sam"})
    s.lines = [(100, 600, "ok"), (400, 500, "ok")]                # a chat-list preview, and the other person's "ok"
    with pytest.raises(ToolError, match="Nothing was deleted"):
        run(whatsapp.whatsapp_delete_last("Sam", "ok", False))
    assert s.clicks == []
    s.lines = [(800, 400, "book the hall")]                       # "ok" only inside a word
    with pytest.raises(ToolError, match="Nothing was deleted"):
        run(whatsapp.whatsapp_delete_last("Sam", "ok", False))


@pytest.mark.parametrize("menu, dialog", [("Delete chat", "Delete"), ("Delete", "Delete")])
def test_delete_never_confirms_a_whole_chat(wa_db, monkeypatch, menu, dialog):
    s = WhatsAppScreen(monkeypatch, opens={"9555": "Sam"})
    s.lines = [(800, 400, "ok"), (820, 420, menu), (500, 401, dialog)]
    with pytest.raises(ToolError, match="nothing was deleted"):
        run(whatsapp.whatsapp_delete_last("Sam", "ok", False))
    assert len(s.clicks) == (1 if menu == "Delete chat" else 2)       # at most the message and its menu, no confirmation


# ---------------------------------------------------------------- Instagram
def _ig(monkeypatch, threads=None, box="OK", press=(0, ""), left=(0, "")):
    log = {"urls": [], "osa": []}

    async def js(url, script, **k):
        log["urls"].append(url)
        return box if "direct/t/" in url else "200 " + json.dumps({"inbox": {"threads": threads or []}})

    async def osa(s, timeout=0):
        log["osa"].append(s)
        return press if "key code 36" in s else left
    monkeypatch.setattr(inbox, "_safari_js", js)
    monkeypatch.setattr(registry, "osa", osa)
    _quick(monkeypatch)
    return log


def test_instagram_never_takes_a_name_inside_a_name_or_a_group_he_is_in():
    joanna = {"thread_id": "1", "thread_title": "Joanna", "users": [{"username": "jo"}]}
    trip = {"thread_id": "2", "thread_title": "Maya, Ravi", "users": [{"username": "maya"}, {"username": "ravi"}]}
    with pytest.raises(ToolError, match="closest is Joanna"):
        inbox._pick_thread([joanna], "Ann")
    with pytest.raises(ToolError, match="cannot find"):
        inbox._pick_thread([trip], "Maya")
    assert inbox._pick_thread([trip], "maya, ravi") is trip


def test_instagram_question_names_the_chat_and_pins_it(monkeypatch):
    log = _ig(monkeypatch, [{"thread_id": "7", "thread_title": "Sam Reddy", "users": [{"username": "sreddy"}]}])
    t = REGISTRY["instagram_send"]
    inp = run(t.resolve({"to": "sam", "text": "hi"}))
    assert t.describe(inp) == "Send on Instagram to Sam Reddy (@sreddy): hi" and inp["thread"] == "7"
    log["urls"].clear()
    assert run(t.handler(**inp)) == "Sent to Sam Reddy (@sreddy) on Instagram."
    assert log["urls"] == ["https://www.instagram.com/direct/t/7/"]              # not looked up a second time
    assert "/direct/t/7" in log["osa"][0] and "frontmost" in log["osa"][0]


@pytest.mark.parametrize("kw, said", [({"press": (0, "NOTFRONT")}, "not in front"), ({"left": (0, "LEFT")}, "was not sent"),
                                      ({"box": "DRAFT my old text"}, "my old text")])
def test_instagram_says_so_when_it_was_not_sent(monkeypatch, kw, said):
    log = _ig(monkeypatch, **kw)
    with pytest.raises(ToolError, match=said):
        run(inbox.instagram_send("Sam", "hi", thread="7"))
    if "box" in kw:
        assert log["osa"] == []                                                   # nothing was pressed


def test_a_safari_problem_names_the_page_it_was_about(monkeypatch):
    async def sh(*a, **k):
        return 0, ""

    async def osa(*a, **k):
        return 1, "boom"
    monkeypatch.setattr(registry, "sh", sh)
    monkeypatch.setattr(registry, "osa", osa)
    for url, word in (("https://shop.com/x", "that page"), ("https://www.instagram.com/direct/inbox/", "Instagram")):
        with pytest.raises(ToolError, match=f"read {word}"):
            run(inbox._safari_js(url, "1"))


# ---------------------------------------------------------------- mail
def _mail_app(monkeypatch, *answers):
    scripts = []
    left = list(answers)

    async def osa(script, timeout=0):
        scripts.append(script)
        return left.pop(0) if len(left) > 1 else left[0]
    monkeypatch.setattr(registry, "osa", osa)
    return scripts


def _found(*rows):
    return 0, "".join("\x1f".join(r) + "\x1e" for r in rows)


def test_an_unknown_mail_number_is_not_the_first_mail(monkeypatch):
    monkeypatch.setattr(mail, "_listed", {})
    monkeypatch.setattr(mail, "_extra", [{"n": "X2", "sender": "Bank", "subject": "Fee", "date": "today", "account": "n@b.com"}])
    scripts = _mail_app(monkeypatch, (0, "From: A"))
    for bad in ("n3", "the third", "X9"):
        with pytest.raises(ToolError):
            run(mail.read_mail(bad))
    assert scripts == []
    assert "Subject: Fee" in run(mail.read_mail("x2"))
    for good in ("3.", "#3", 3):
        run(mail.read_mail(good))
        assert "message 3 of inbox" in scripts[-1]


def test_extra_accounts_have_numbers_of_their_own(monkeypatch):
    monkeypatch.setattr(emailaccounts, "accounts", lambda: [{"email": "uma@b.com"}, {"email": "una@b.com"}])
    monkeypatch.setattr(emailaccounts, "fetch_unread", lambda acc: [{"id": "", "sender": "s", "address": "s@b.com", "subject": "x",
                                                                     "date": "", "account": acc["email"]}])
    assert [r["n"] for r in run(emailaccounts.rows())] == ["X1", "X2"]


def test_a_background_check_does_not_change_what_u1_means(monkeypatch):
    monkeypatch.setattr(mail, "_uni_cache", [])
    monkeypatch.setattr(mail, "_listed", {})
    monkeypatch.setattr(mail, "uni_note", "")
    now = {"rows": [{"n": "U1", "id": "1", "sender": "a", "address": "a@b.com", "subject": "Hall ticket", "date": "", "uni": True,
                     "score": 2, "why": "university"}]}

    async def none(*a, **k):
        return []

    async def uni():
        return now["rows"]
    monkeypatch.setattr(mail, "mailapp_rows", none)
    monkeypatch.setattr(mail, "uni_rows", uni)
    monkeypatch.setattr(emailaccounts, "rows", none)
    assert "U1. a | Hall ticket" in run(mail.mail_attention())
    now["rows"] = [dict(now["rows"][0], subject="Canteen notice")]
    run(mail.unread_rows(quiet=True))                                  # the mail watcher
    assert "Hall ticket" in run(mail.read_mail("U1"))
    run(mail.mail_attention())                                         # a new list: now it is the new one
    assert "Canteen notice" in run(mail.read_mail("U1"))


def test_uni_rows_itself_leaves_the_numbers_alone(monkeypatch):
    from jarvis import config
    monkeypatch.setattr(config, "UNI_MAIL", "me@example.edu")
    monkeypatch.setattr(mail, "_uni_cache", [{"n": "U1", "subject": "Hall ticket"}])

    async def yes(app):
        return True
    monkeypatch.setattr(mail, "_running", yes)
    _mail_app(monkeypatch, (0, "<feed><entry><title>Canteen</title></entry></feed>"))
    assert run(mail.uni_rows())[0]["subject"] == "Canteen" and mail._uni_cache[0]["subject"] == "Hall ticket"


def test_a_listed_number_means_that_message_when_new_mail_comes(monkeypatch):
    monkeypatch.setattr(mail, "_listed", {})
    scripts = _mail_app(monkeypatch, (0, "UNREAD 1\n3. A | s | d | acc\x1f<m3@example.com>\n"), (0, "From: A"), (0, "GONE"), (0, "x"))
    out = run(mail.check_mail())
    assert "3. A | s | d | acc" in out and "m3@example.com" not in out
    run(mail.read_mail("3"))
    assert '"<m3@example.com>"' in scripts[-1]
    with pytest.raises(ToolError, match="no longer in the inbox"):
        run(mail.read_mail("3"))
    monkeypatch.setattr(mail, "_listed", {"1": ("<old@example.com>", time.time()), "2": ("<old@example.com>", 0.0)})
    run(mail.read_mail())                                             # no number: the newest one
    assert "old@example.com" not in scripts[-1]
    run(mail.read_mail("2"))                                          # listed long ago: the place in the inbox again
    assert "old@example.com" not in scripts[-1]


def test_reply_question_shows_the_real_mail_and_goes_to_that_one(monkeypatch):
    scripts = _mail_app(monkeypatch, _found(("Lab 4", "Sam Rao <sam@b.com>", "<1@example.com>"),
                                            ("Sale", "Samsung <x@shop.com>", "<2@example.com>")), (0, "Lab 4\x1fSam Rao <sam@b.com>"))
    t = REGISTRY["send_reply"]
    inp = run(t.resolve({"sender": "Sam", "body": "ok"}))
    assert t.describe(inp) == "Send a reply to Sam Rao <sam@b.com>, about: Lab 4: ok"
    run(t.handler(**inp))
    assert 'message id is "<1@example.com>"' in scripts[-1] and len(scripts) == 2


def test_two_people_or_only_a_near_name_is_asked_about(monkeypatch):
    for tool in (lambda: mail.send_reply("Sam", "", "ok"), lambda: mail.trash_mail("Sam")):
        scripts = _mail_app(monkeypatch, _found(("a", "Sam Rao <s1@b.com>", "<1@b.com>"), ("b", "Sam Jain <s2@b.com>", "<2@b.com>")))
        with pytest.raises(ToolError, match="More than one person"):
            run(tool())
        assert len(scripts) == 1
        scripts = _mail_app(monkeypatch, _found(("Sale", "Samsung <x@shop.com>", "<2@b.com>")))
        with pytest.raises(ToolError, match="closest is from Samsung"):
            run(tool())
        assert len(scripts) == 1


def test_several_addresses_are_several_recipients(monkeypatch):
    assert mail.addresses('a@b.com, "Rao, Bob" <b@b.com>; c@b.com and d@b.com.') == ["a@b.com", "b@b.com", "c@b.com", "d@b.com"]
    assert mail.addresses("a@b.com, Bob") == [] and mail.addresses("Bob") == []
    scripts = _mail_app(monkeypatch, (0, ""))
    assert run(mail.send_mail("a@b.com, b@b.com", "s", "b")) == "Sent to a@b.com, b@b.com."
    assert scripts[0].count("make new to recipient") == 2 and "a@b.com, b@b.com" not in scripts[0]
    with pytest.raises(ToolError):
        run(mail.send_mail("a@b.com, Bob", "s", "b"))
    assert len(scripts) == 1


def test_a_slow_send_is_not_called_unsent(monkeypatch):
    _mail_app(monkeypatch, (124, "timed out"))
    with pytest.raises(ToolError, match="Sent folder"):
        run(mail.send_mail("a@b.com", "s", "b"))


def test_gmail_address_without_the_sentence_full_stop(monkeypatch):
    from jarvis import memory, tabs
    opened = []

    async def page(url, *a, **k):
        opened.append(url)
    monkeypatch.setattr(tabs, "open_page", page)
    monkeypatch.setattr(memory, "facts", lambda: ["His work mail is me@example.com."])
    run(mail.open_gmail("work"))
    assert opened == ["https://mail.google.com/mail/u/?authuser=me@example.com"]


def test_imap_checks_the_certificate(monkeypatch):
    got = {}

    class Fake:
        def __init__(self, host, timeout=None, ssl_context=None):
            got["ctx"] = ssl_context
            raise ssl.SSLCertVerificationError("self-signed")
    monkeypatch.setattr(emailaccounts.imaplib, "IMAP4_SSL", Fake)
    out = emailaccounts.test("me@example.com", "pw")
    assert got["ctx"].verify_mode == ssl.CERT_REQUIRED and got["ctx"].check_hostname is True
    assert "could not be verified" in out


def test_a_mail_without_message_id_has_no_made_up_id(monkeypatch):
    from jarvis import mailwatch

    class Fake:
        subject = "Fee due"

        def __init__(self, *a, **k): pass
        def login(self, *a): pass
        def select(self, *a, **k): return "OK", [b"1"]
        def search(self, *a): return "OK", [b"1"]
        def logout(self): pass
        def fetch(self, *a):
            return "OK", [(b"1", f"From: Office <o@uni.edu>\r\nSubject: {Fake.subject}\r\n\r\n".encode())]
    monkeypatch.setattr(emailaccounts.imaplib, "IMAP4_SSL", Fake)
    monkeypatch.setattr(emailaccounts, "_password", lambda a: "pw")
    first = emailaccounts.fetch_unread({"email": "me@x.com"})[0]
    Fake.subject = "Security alert"                                   # the first was deleted; this one took its place
    second = emailaccounts.fetch_unread({"email": "me@x.com"})[0]
    assert mailwatch._mid(first) != mailwatch._mid(second)


# ---------------------------------------------------------------- calendar, reminders, Messages
def _eventkit(monkeypatch, state, events=()):
    class Date:
        def __init__(self, t): self.t = t
        def timeIntervalSince1970(self): return self.t

    class Event:
        def __init__(self, title, at, cal, whole=False): self.v = (title, at, cal, whole)
        def title(self): return self.v[0]
        def startDate(self): return Date(self.v[1].timestamp())
        def isAllDay(self): return self.v[3]
        def calendar(self): return types.SimpleNamespace(title=lambda: self.v[2])

    class Store:
        @classmethod
        def alloc(cls): return cls()
        def init(self): return self
        @staticmethod
        def authorizationStatusForEntityType_(kind): return state
        def predicateForEventsWithStartDate_endDate_calendars_(self, a, b, c): return (a.t, b.t)
        def eventsMatchingPredicate_(self, span): return [Event(*e) for e in events if span[0] <= e[1].timestamp() < span[1]]
    ek = types.ModuleType("EventKit")
    ek.EKEntityTypeEvent, ek.EKEventStore = 0, Store
    fd = types.ModuleType("Foundation")
    fd.NSDate = types.SimpleNamespace(dateWithTimeIntervalSince1970_=Date)
    monkeypatch.setitem(sys.modules, "EventKit", ek)
    monkeypatch.setitem(sys.modules, "Foundation", fd)


def test_calendar_asks_the_store_that_knows_repeating_events(monkeypatch):
    lecture = dt.datetime(2026, 12, 23, 10, 0)
    _eventkit(monkeypatch, 3, [("Exam", lecture + dt.timedelta(hours=2), "Uni"), ("Lecture", lecture, "Home"),
                               ("Christmas", lecture, "Holidays in India", True)])
    scripts = _mail_app(monkeypatch, (1, "no"))
    out = run(personal.calendar_events("2026-12-23"))
    assert out.splitlines() == ["Lecture | Wednesday, 23 December 2026 at 10:00 | Home",
                                "Exam | Wednesday, 23 December 2026 at 12:00 | Uni"] and scripts == []
    assert "Christmas | Wednesday, 23 December 2026, all day" in run(personal.calendar_events("2026-12-23", 1, True))


def test_calendar_without_that_access_says_what_may_be_missing(monkeypatch):
    _eventkit(monkeypatch, 2)
    scripts = []

    async def osa(s, timeout=0):
        scripts.append(s)
        if "name of calendars" in s:
            return 0, "Home\nWork, shared\nHome\nBirthdays"
        return (0, "Gym | d | Home\n") if "calendar 1 " in s else (124, "timed out") if "calendar 2 " in s else (1, "error -1728")
    monkeypatch.setattr(registry, "osa", osa)
    out = run(personal.calendar_events("2026-12-23"))
    assert len(scripts) == 4 and "Gym | d | Home" in out                    # both calendars called Home, no birthdays
    assert "too slow and are not included: Work, shared." in out and "could not be read and are not included: Home." in out
    assert "Repeating events may be missing" in out


def test_messages_keeps_line_breaks(monkeypatch):
    scripts = _mail_app(monkeypatch, (0, ""))
    run(personal.send_message("me@example.com", "one\ntwo"))
    assert 'send ("one" & linefeed & "two") to participant' in scripts[0]


def test_a_reminder_for_a_time_that_has_passed_is_not_set(monkeypatch):
    scripts = _mail_app(monkeypatch, (0, ""))
    with pytest.raises(ToolError, match="already passed"):
        run(personal.add_reminder("call", (dt.datetime.now() - dt.timedelta(days=1)).strftime("%Y-%m-%d %H:%M")))
    assert scripts == []
    tomorrow = (dt.datetime.now() + dt.timedelta(days=1)).date()
    for said, hour in (("tonight at 12", 0), ("tonight at 1 am", 1)):
        got = personal._parse(said)
        assert (got.date(), got.hour) == (tomorrow, hour)
    assert personal._parse("tonight at 9").hour == 21


# ---------------------------------------------------------------- away mode
@pytest.fixture
def held(tmp_path, monkeypatch):
    monkeypatch.setattr(away, "STATE", tmp_path / "away.json")

    async def draft(row):
        return f"reply to {row['who']}"
    monkeypatch.setattr(away, "write_draft", draft)
    away._save({"away": True})

    async def add(*rows):
        return await away.check(hub, rows=list(rows))
    return add


def _msg(who, text="hi", **k):
    return {"source": "whatsapp", "who": who, "texts": [text] if text else [], **k}


def test_the_same_words_or_a_second_photo_later_are_new_messages(held):
    assert run(held(_msg("Mom", "call me", stamp="1"))) == 1
    assert run(held(_msg("Mom", "call me", stamp="1"))) == 0
    run(away.drop_draft(1))
    assert run(held(_msg("Mom", "call me", stamp="2"))) == 1
    assert run(held(_msg("Mom", "", stamp="3"))) == 1 and run(held(_msg("Mom", "", stamp="4"))) == 1


def test_chats_handled_before_the_key_change_are_not_drafted_again(held):
    row = _msg("Mom", "call me", stamp="1")
    away._save({"away": True, "drafts": [], "seen": [away.old_key(row)]})
    assert run(held(row)) == 0
    assert run(held(dict(row, stamp="2"))) == 1                       # only once: the next one is new


def test_chat_rows_carry_the_time_of_the_newest_message(tmp_path):
    db = tmp_path / "c.sqlite"
    con = sqlite3.connect(db)
    con.executescript("""CREATE TABLE ZWACHATSESSION (Z_PK INTEGER, ZPARTNERNAME TEXT, ZUNREADCOUNT INTEGER, ZCONTACTJID TEXT, ZLASTMESSAGEDATE REAL);
    CREATE TABLE ZWAMESSAGE (ZCHATSESSION INTEGER, ZISFROMME INTEGER, ZMESSAGEDATE REAL, ZTEXT TEXT);
    INSERT INTO ZWACHATSESSION VALUES (1, 'Mom', 1, '91@s.whatsapp.net', 5);
    INSERT INTO ZWAMESSAGE VALUES (1, 0, 800000000, NULL);""")
    con.commit()
    one = inbox.whatsapp_rows(db)[0]
    con.execute("INSERT INTO ZWAMESSAGE VALUES (1, 0, 800000900, NULL)")
    con.commit()
    two = inbox.whatsapp_rows(db)[0]
    con.close()
    assert one["texts"] == [] and one["when"] and away.key(one) != away.key(two)
    ig = lambda t: inbox.parse_ig_inbox("200 " + json.dumps({"inbox": {"threads": [
        {"thread_id": "1", "thread_title": "m", "read_state": 1, "items": [{"user_id": "2", "text": "hi", "timestamp": t}]}]}}))[0]
    assert away.key(ig("100")) != away.key(ig("200"))


def test_numbers_do_not_move_when_one_is_handled(held):
    run(held(_msg("A"), _msg("B"), _msg("C")))
    run(away.drop_draft(1))
    assert "2. B" in away.drafts_text() and "3. C" in away.drafts_text()
    assert run(away.drop_draft(2)) == "Dropped the reply to B."
    with pytest.raises(ToolError, match="no reply number 2"):
        run(away.drop_draft(2))
    run(held(_msg("D")))
    assert "4. D" in away.drafts_text()                               # an old number is not given to another reply


def test_replies_held_by_an_older_version_get_lasting_numbers(held):
    away.STATE.write_text(json.dumps({"away": True, "drafts": [
        {"key": k, "who": k, "source": "whatsapp", "draft": "x", "status": "held"} for k in "ABC"]}))
    run(away.drop_draft(1))
    run(away.drop_draft(2))
    assert [x["who"] for x in away._held(away._load())] == ["C"]


def test_held_replies_go_to_the_very_chat(held, monkeypatch, wa_db):
    got = []

    async def wa(to, text, jid=""):
        got.append(jid)

    async def ig(to, text, thread=""):
        got.append(thread)
    monkeypatch.setattr(whatsapp, "whatsapp_send", wa)
    monkeypatch.setattr(inbox, "instagram_send", ig)
    run(held(_msg("Ravi", thread="913333" + P), dict(_msg("maya"), source="instagram", thread="7")))
    assert "Ravi (number ending 3333)" in REGISTRY["send_draft"].describe({"number": 1})
    run(away.send_draft(1))
    run(away.send_draft(2))
    assert got == ["913333" + P, "7"]


def _stop_while(monkeypatch, marker, answer=(0, "")):
    """Mail or WhatsApp where the script holding `marker` takes a moment in a thread, which a Stop does not end."""
    ran = []

    def slow(script):
        time.sleep(0.15)
        ran.append(script)
        return answer
    old = registry.osa

    async def osa(script, timeout=0):
        if marker in script:
            return await asyncio.to_thread(slow, script)
        return await old(script, timeout)
    monkeypatch.setattr(registry, "osa", osa)
    return ran


@pytest.mark.parametrize("source", ["mail", "whatsapp"])
def test_a_stop_while_it_is_going_out_never_sends_it_twice(held, monkeypatch, wa_db, source):
    if source == "mail":
        row = {"source": "mail", "who": "Sam", "texts": ["Lab"], "id": "<1@example.com>", "address": "s@b.com", "subject": "Lab"}
        ran = _stop_while(monkeypatch, "send r", (0, "Lab\x1fSam"))
    else:
        WhatsAppScreen(monkeypatch, opens={"9555": "Sam"})
        row = _msg("Sam", thread="9555" + P)
        ran = _stop_while(monkeypatch, "key code 36")

    async def go():
        await held(row)
        t = asyncio.ensure_future(away.send_draft(1))
        for _ in range(400):
            await _real_sleep(0.005)
            if not away._SENDING or t.done():
                continue
            if source == "mail" or any(x.get_name() for x in asyncio.all_tasks() if "press" in repr(x)):
                break
        await _real_sleep(0.03)
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t
        with pytest.raises(ToolError, match="being sent right now"):       # it is still going out
            await away.send_draft(1)
        with pytest.raises(ToolError, match="cannot be dropped"):
            await away.drop_draft(1)
        await _real_sleep(0.3)
        with pytest.raises(ToolError, match="no reply number 1"):          # and then it is marked as sent
            await away.send_draft(1)
    run(go())
    assert len(ran) == 1 and not away._SENDING


def test_a_stop_before_anything_went_out_keeps_the_reply(held, monkeypatch, wa_db):
    s = WhatsAppScreen(monkeypatch, opens={"9555": "Sam"})

    async def slow(*a, **k):
        await _real_sleep(5)
    monkeypatch.setattr(whatsapp, "_click_box", slow)

    async def go():
        await held(_msg("Sam", thread="9555" + P))
        t = asyncio.ensure_future(away.send_draft(1))
        await _real_sleep(0.1)
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t
        await _real_sleep(0.05)
    run(go())
    assert s.sent == [] and "1. Sam" in away.drafts_text() and not away._SENDING


# ---------------------------------------------------------------- phone
def test_a_message_sent_while_the_link_was_down_is_read_once(monkeypatch):
    from aiohttp import web
    routed, asked, noted = [], [], []
    now = 1_800_000_000
    ev = lambda **k: (json.dumps(k) + "\n").encode()

    async def stream(req):
        asked.append(req.query.get("since"))
        r = web.StreamResponse()
        await r.prepare(req)
        if len(asked) == 1:
            await r.write(ev(event="open", time=now) + ev(event="message", id="a", time=now + 5, message="first"))
        elif len(asked) == 2:
            await r.write(ev(event="open", time=now + 400)
                          + ev(event="message", id="a", time=now + 5, message="first")
                          + ev(event="message", id="b", time=now + 10, message="open safari")
                          + ev(event="message", id="c", time=now + 350, message="yes")
                          + ev(event="message", id="d", time=now + 360, message="what is the time"))
        return r

    async def go():
        app = web.Application()
        app.router.add_get("/{t}/json", stream)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        monkeypatch.setattr(phone, "SERVER", f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}")
        monkeypatch.setattr(phone, "IN", "x" * 30)
        monkeypatch.setattr(phone, "_route", routed.append)
        monkeypatch.setattr(phone._hub, "activity", lambda text, *a: noted.append(text))
        real, monkey = asyncio.sleep, []

        async def nap(s=0, *a):
            await real(min(s, 0.01))
        monkeypatch.setattr(phone.asyncio, "sleep", nap)
        t = asyncio.ensure_future(phone.listen())
        while len(asked) < 3:
            await real(0.01)
        t.cancel()
        await asyncio.gather(t, return_exceptions=True)
        await runner.cleanup()
    run(asyncio.wait_for(go(), 10))
    assert routed == ["first", "what is the time"]                       # not the stale one, not the old bare yes
    assert asked[:2] == [None, str(now + 5)] and len(noted) == 2


def test_phone_setup_makes_two_long_names_and_short_ones_are_warned_about(monkeypatch, tmp_path):
    from jarvis import keystore
    monkeypatch.setattr(keystore, "ENV", tmp_path / ".env")
    monkeypatch.setenv("JARVIS_NTFY_IN", "")
    monkeypatch.setenv("JARVIS_NTFY_OUT", "")
    monkeypatch.setattr(phone, "IN", "")
    monkeypatch.setattr(phone, "OUT", "kept-by-him-0123456789")
    said = phone.setup()
    env = (tmp_path / ".env").read_text()
    made = env.split("JARVIS_NTFY_IN=")[1].strip()
    assert len(made) >= 32 and made in said and "JARVIS_NTFY_OUT=" not in env and "kept-by-him" in said
    monkeypatch.setattr(phone, "IN", "jarvis")
    assert "JARVIS_NTFY_IN" in phone.warn_if_short() and "jarvis " not in phone.warn_if_short().split("in .env")[0]
    monkeypatch.setattr(phone, "IN", made)
    assert phone.warn_if_short() == ""
