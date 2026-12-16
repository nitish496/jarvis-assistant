"""Audit fixes in the data tools. No microphone, network or real app is used."""
import asyncio
import json
import sqlite3

import pytest

from jarvis.tools import agent, files, inbox, mail, music, registry, screen, web, whatsapp
from jarvis.tools.registry import ToolError


def run(c):
    return asyncio.run(c)


# ---- whatsapp: a phone-number chat is checked too
def _setup_wa(monkeypatch, header_words, saved=None):
    async def noop(*a, **k):
        return None

    async def window():
        return (0.0, 0.0, 1000.0, 700.0)

    seen = []

    async def find_text(text, **k):
        seen.append(text)
        return (1, 1, text) if text in header_words else None

    async def sh(*a, **k):
        return 0, ""
    monkeypatch.setattr(whatsapp, "_front", noop)
    monkeypatch.setattr(whatsapp, "_window", window)
    monkeypatch.setattr(whatsapp.asyncio, "sleep", noop)
    monkeypatch.setattr(registry, "sh", sh)
    monkeypatch.setattr(screen, "find_text", find_text)
    monkeypatch.setattr(whatsapp, "name_for_number", lambda d, db=None: saved)
    return seen


def test_number_chat_that_did_not_open_stops(monkeypatch):
    seen = _setup_wa(monkeypatch, header_words=[])                     # old chat stays in front
    with pytest.raises(ToolError, match="did not open"):
        run(whatsapp._open_chat("+91 98765 43210"))
    assert "3210" in seen


def test_number_chat_ok_by_last_digits_or_saved_name(monkeypatch):
    _setup_wa(monkeypatch, header_words=["3210"])
    assert run(whatsapp._open_chat("+91 98765 43210")) == "+91 98765 43210"
    _setup_wa(monkeypatch, header_words=["Ravi"], saved="Ravi")
    assert run(whatsapp._open_chat("919876543210")) == "919876543210"


def test_name_for_number(tmp_path):
    db = tmp_path / "w.sqlite"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE ZWACHATSESSION (ZPARTNERNAME TEXT, ZCONTACTJID TEXT, ZREMOVED INTEGER)")
    con.execute("INSERT INTO ZWACHATSESSION VALUES ('Ravi', '919876543210@s.whatsapp.net', 0)")
    con.commit(); con.close()
    assert whatsapp.name_for_number("919876543210", db=db) == "Ravi"
    assert whatsapp.name_for_number("911111111111", db=db) is None


# ---- mail
def test_compose_keeps_backslash_n_text_and_line_breaks():
    s = mail._compose("a@b.c", "C:\\new", mail._body("C:\\new folder\nsecond line\r\n\r\nthird"), False)
    assert 'subject:"C:\\\\new"' in s                                   # backslash and n both kept
    assert '"C:\\\\new folder" & linefeed & "second line" & linefeed & "" & linefeed & "third"' in s
    assert "\n\"ew" not in s


def test_check_mail_asks_in_bulk(monkeypatch):
    got = []

    async def osa(script, timeout=0):
        got.append(script)
        return 0, "UNREAD 1\n1. A | s | d | acc\n"
    monkeypatch.setattr(registry, "osa", osa)
    run(mail.check_mail())
    run(mail.read_mail(search="x"))
    assert "messages 1 thru total of inbox" in got[0] and "name of account of mailbox of messages" in got[0]
    assert "set c to message i of inbox" not in got[1] and "subject of messages 1 thru total" in got[1]


# ---- files
def test_read_text_file_reads_only_the_head(tmp_path, monkeypatch):
    monkeypatch.setattr(files, "HOME", tmp_path.resolve())
    f = tmp_path / "big.txt"
    f.write_bytes(b"a" * 50000)
    out = run(files.read_text_file(str(f)))
    assert out.endswith("[truncated]") and out.startswith("a" * 100)


# ---- agent
def test_timer_reports_what_was_set(monkeypatch):
    async def go(arg):
        r = await agent.set_timer(arg)
        for t in list(agent._timers):
            t.cancel()
        return r
    assert "0.0833333 minutes" in run(go(0)) or "0.0833" in run(go(0))
    assert "1440 minutes" in run(go(99999))
    assert "5 minutes" in run(go("5"))


# ---- music
def test_youtube_title_escapes():
    assert music._unescape("Café \\u0026 Bar") == "Café & Bar"
    assert music._unescape("plain") == "plain"


# ---- web
class _Content:
    def __init__(self, data):
        self.data = data

    async def read(self, n):
        out, self.data = self.data[:min(n, 1000)], self.data[min(n, 1000):]   # short reads, like a socket
        return out


class _Resp:
    status = 200
    charset = "utf-8"

    def __init__(self, data):
        self.content = _Content(data)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


def test_get_caps_the_body(monkeypatch):
    import aiohttp

    class Sess:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        def get(self, url, **k): return _Resp(b"x" * 3_000_000)
    monkeypatch.setattr(aiohttp, "ClientSession", Sess)
    assert len(run(web._get("http://x"))) == 2_000_000


# ---- inbox
def _ig(items, seen=None):
    th = {"thread_id": "t", "thread_title": "maya", "read_state": 1, "items": items}
    if seen is not None:
        th["last_seen_at"] = {"1": {"timestamp": str(seen)}}
    return "200 " + json.dumps({"viewer": {"pk": "1"}, "inbox": {"threads": [th]}})


def test_instagram_unread_counts_only_newer_messages():
    items = [{"user_id": "2", "timestamp": "300", "text": "c"}, {"user_id": "1", "timestamp": "250", "text": "me"},
             {"user_id": "2", "timestamp": "100", "text": "a"}]
    assert inbox.parse_ig_inbox(_ig(items, seen=200))[0]["unread"] == 1
    assert inbox.parse_ig_inbox(_ig(items))[0]["unread"] == 1            # unknown: the thread counts once


def test_instagram_send_non_json_200_is_a_clear_error(monkeypatch):
    async def js(*a, **k):
        return "200 <html>login</html>"
    monkeypatch.setattr(inbox, "_safari_js", js)
    with pytest.raises(ToolError, match="could not be read"):
        run(inbox.instagram_send("maya", "hi"))


def test_instagram_send_never_guesses_between_two_chats_that_match(monkeypatch):
    threads = [{"thread_id": "1", "thread_title": "Samantha", "users": [{"username": "samantha.k"}]},
               {"thread_id": "2", "thread_title": "Sam Reddy", "users": [{"username": "sreddy"}]},
               {"thread_id": "3", "thread_title": "Sam", "users": [{"username": "sam_x"}]}]
    opened = []

    async def js(url, script, **k):
        if "direct/t/" in url:
            opened.append(url)
            return "OK"
        return "200 " + json.dumps({"inbox": {"threads": threads}})

    async def osa(*a, **k):
        return 0, ""
    monkeypatch.setattr(inbox, "_safari_js", js)
    monkeypatch.setattr(registry, "osa", osa)
    with pytest.raises(ToolError, match="More than one"):
        run(inbox.instagram_send("sa", "hi"))
    assert opened == []
    run(inbox.instagram_send("Sam", "hi"))                           # an exact name wins
    assert opened == ["https://www.instagram.com/direct/t/3/"]


def test_two_chats_with_exactly_the_same_name_are_asked_about_not_guessed():
    import pytest
    from jarvis.tools.inbox import _pick_thread
    from jarvis.tools.registry import ToolError
    group = {"thread_id": "1", "thread_title": "Sam", "users": [{"username": "a"}, {"username": "b"}]}
    other_group = {"thread_id": "2", "thread_title": "Sam", "users": [{"username": "c"}, {"username": "d"}]}
    with pytest.raises(ToolError, match="More than one"):
        _pick_thread([group, other_group], "Sam")
    solo = {"thread_id": "3", "thread_title": "Sam", "users": [{"username": "sam", "full_name": "Sam"}]}
    assert _pick_thread([group, solo], "Sam") is solo          # his own chat over a group of the same name
