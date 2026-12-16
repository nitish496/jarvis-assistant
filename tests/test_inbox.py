"""WhatsApp and Instagram unread, the briefing card, and away mode. No real app, account or model is used."""
import asyncio
import json
import sqlite3

import pytest

from jarvis.tools import inbox
from jarvis.tools.registry import ToolError


def _fake_whatsapp(path):
    con = sqlite3.connect(path)
    con.executescript("""
    CREATE TABLE ZWACHATSESSION (Z_PK INTEGER PRIMARY KEY, ZPARTNERNAME TEXT, ZUNREADCOUNT INTEGER,
        ZCONTACTJID TEXT, ZLASTMESSAGEDATE REAL, ZARCHIVED INTEGER, ZREMOVED INTEGER);
    CREATE TABLE ZWAMESSAGE (Z_PK INTEGER PRIMARY KEY, ZCHATSESSION INTEGER, ZISFROMME INTEGER,
        ZMESSAGEDATE REAL, ZTEXT TEXT);
    INSERT INTO ZWACHATSESSION VALUES (1, 'Ravi', 2, '91@s.whatsapp.net', 800000000, 0, 0);
    INSERT INTO ZWACHATSESSION VALUES (2, 'Class group', 5, '123@g.us', 799999000, 0, 0);
    INSERT INTO ZWACHATSESSION VALUES (3, 'Read chat', 0, '92@s.whatsapp.net', 800000500, 0, 0);
    INSERT INTO ZWACHATSESSION VALUES (4, 'Archived', 3, '93@s.whatsapp.net', 800000600, 1, 0);
    INSERT INTO ZWAMESSAGE VALUES (1, 1, 0, 799990000, 'old one');
    INSERT INTO ZWAMESSAGE VALUES (2, 1, 1, 799995000, 'my own reply');
    INSERT INTO ZWAMESSAGE VALUES (3, 1, 0, 799999990, 'are you coming tomorrow?');
    INSERT INTO ZWAMESSAGE VALUES (4, 1, 0, 800000000, 'bring the notes');
    INSERT INTO ZWAMESSAGE VALUES (5, 2, 0, 799999000, 'exam moved to friday');
    """)
    con.commit()
    con.close()


def test_whatsapp_unread_from_its_own_file(tmp_path):
    db = tmp_path / "ChatStorage.sqlite"
    _fake_whatsapp(db)
    rows = inbox.whatsapp_rows(db)
    assert [r["who"] for r in rows] == ["Ravi", "Class group"]           # unread only, archived left out
    assert rows[0]["texts"] == ["are you coming tomorrow?", "bring the notes"]   # theirs only, oldest first
    assert rows[1]["group"] is True
    text = inbox.chats_text(rows, "WhatsApp")
    assert text.startswith("Unread WhatsApp: 7 messages in 2 chats.")
    assert "Class group (group): exam moved to friday" in text


def test_whatsapp_missing_file_says_why(tmp_path):
    with pytest.raises(ToolError):
        inbox.whatsapp_rows(tmp_path / "nope.sqlite")


def test_instagram_inbox_parsed():
    data = {"viewer": {"pk": "1"}, "inbox": {"threads": [
        {"thread_id": "t1", "thread_title": "maya", "read_state": 1, "users": [{"username": "maya"}],
         "items": [{"user_id": "2", "item_type": "text", "text": "did you see the reel?"},
                   {"user_id": "2", "item_type": "clip"}]},
        {"thread_id": "t2", "thread_title": "old", "read_state": 0, "items": [{"user_id": "3", "text": "hi"}]},
        {"thread_id": "t3", "thread_title": "me last", "read_state": 1, "items": [{"user_id": "1", "text": "mine"}]},
    ]}}
    rows = inbox.parse_ig_inbox("200 " + json.dumps(data))
    assert [r["who"] for r in rows] == ["maya", "me last"]
    assert rows[0]["texts"] == ["(shared a reel)", "did you see the reel?"]
    assert rows[1]["texts"] == []


def test_instagram_signed_out_says_so():
    with pytest.raises(ToolError, match="not signed in"):
        inbox.parse_ig_inbox('403 {"message":"login_required"}')


def test_briefing_card_shows_chats():
    from jarvis.brain import briefing_rows
    data = ("## WhatsApp unread\nUnread WhatsApp: 3 messages in 2 chats.\n1. a: b\n"
            "## Instagram unread\nNo unread Instagram messages.\n## Tasks\nNo open tasks.\n")
    rows = {r["label"]: r["value"] for r in briefing_rows(data)}
    assert rows["CHATS"] == "3 on WhatsApp · none on Instagram"


def test_away_mode_drafts_and_holds(tmp_path, monkeypatch):
    from jarvis import away
    monkeypatch.setattr(away, "STATE", tmp_path / "away.json")

    async def fake_draft(row):
        return f"reply to {row['who']}"
    monkeypatch.setattr(away, "write_draft", fake_draft)
    sent = []

    async def fake_send(to, text):
        sent.append((to, text))
        return f"Sent to {to} on WhatsApp."
    import jarvis.tools.whatsapp as wa
    monkeypatch.setattr(wa, "whatsapp_send", fake_send)

    row = {"source": "whatsapp", "who": "Ravi", "texts": ["are you coming?"]}
    assert asyncio.run(away.check(rows=[row])) == 0               # not away: nothing happens
    asyncio.run(away.set_away(True))
    assert asyncio.run(away.check(rows=[row])) == 1
    assert asyncio.run(away.check(rows=[row])) == 0               # same message: drafted once
    assert sent == []                                             # nothing goes out on its own
    out = asyncio.run(away.set_away(False))
    assert "1 reply waiting" in out and "reply to Ravi" in out
    asyncio.run(away.send_draft(1, "yes, see you there"))
    assert sent == [("Ravi", "yes, see you there")]
    assert asyncio.run(away.list_drafts()) == "No replies are waiting."


def test_a_draft_written_while_another_is_sending_is_kept(tmp_path, monkeypatch):
    """Sending a held reply takes seconds. A new message drafted meanwhile must survive the save after the send."""
    from jarvis import away
    monkeypatch.setattr(away, "STATE", tmp_path / "away.json")

    async def fake_draft(row):
        return f"reply to {row['who']}"
    monkeypatch.setattr(away, "write_draft", fake_draft)
    asyncio.run(away.set_away(True))
    asyncio.run(away.check(rows=[{"source": "whatsapp", "who": "Ravi", "texts": ["are you coming?"]}]))

    async def slow_send(to, text):
        await away.check(rows=[{"source": "whatsapp", "who": "Asha", "texts": ["call me"]}])   # arrives mid-send
        return f"Sent to {to}."
    import jarvis.tools.whatsapp as wa
    monkeypatch.setattr(wa, "whatsapp_send", slow_send)
    asyncio.run(away.send_draft(1))
    left = away.drafts_text()
    assert "Asha" in left and "Ravi" not in left


def test_away_send_asks_first():
    from jarvis.tools.registry import REGISTRY
    import jarvis.tools  # noqa: F401
    assert REGISTRY["send_draft"].level == 3 and REGISTRY["instagram_send"].level == 3


def test_find_contact_by_name_in_whatsapp_file(tmp_path):
    import pytest

    from jarvis.tools import whatsapp
    from jarvis.tools.registry import ToolError
    db = tmp_path / "wa.sqlite"
    _fake_whatsapp(db)
    import sqlite3
    con = sqlite3.connect(db)
    con.executescript("""
    INSERT INTO ZWACHATSESSION VALUES (10, 'Sam', 0, '919000000000@s.whatsapp.net', 800000700, 0, 0);
    INSERT INTO ZWACHATSESSION VALUES (11, 'Sam Reddy', 0, '911111111111@s.whatsapp.net', 800000800, 0, 0);
    INSERT INTO ZWACHATSESSION VALUES (12, 'Study group', 0, '5@g.us', 800000900, 0, 0);
    """)
    con.commit(); con.close()
    assert whatsapp.find_contact("sam", db) == ("Sam", "919000000000")      # exact name beats the longer one
    assert whatsapp.find_contact("Ravi", db)[1] == "91"
    assert whatsapp.find_contact("Study group", db) is None                     # groups have no number
    assert whatsapp.find_contact("nobody", db) is None
    con = sqlite3.connect(db)
    con.executescript("""
    INSERT INTO ZWACHATSESSION VALUES (13, 'Sai Kumar', 0, '912@s.whatsapp.net', 800001000, 0, 0);
    INSERT INTO ZWACHATSESSION VALUES (14, 'Sai Teja', 0, '913@s.whatsapp.net', 800001100, 0, 0);
    """)
    con.commit(); con.close()
    with pytest.raises(ToolError):                                              # two different people: ask, do not guess
        whatsapp.find_contact("sai", db)


def test_two_quick_sends_of_one_held_reply_send_it_once(tmp_path, monkeypatch):
    """'Send reply 1' twice in a row (or the model repeating the call): both see it still held while the first sends."""
    from jarvis import away
    from jarvis.tools.registry import ToolError
    monkeypatch.setattr(away, "STATE", tmp_path / "away.json")

    async def fake_draft(row):
        return f"reply to {row['who']}"
    monkeypatch.setattr(away, "write_draft", fake_draft)
    asyncio.run(away.set_away(True))
    asyncio.run(away.check(rows=[{"source": "whatsapp", "who": "Ravi", "texts": ["are you coming?"]}]))
    sent = []

    async def slow_send(to, text):
        await asyncio.sleep(0.05)
        sent.append(to)
        return f"Sent to {to}."
    import jarvis.tools.whatsapp as wa
    monkeypatch.setattr(wa, "whatsapp_send", slow_send)

    async def go():
        return await asyncio.gather(away.send_draft(1), away.send_draft(1), return_exceptions=True)
    first, second = asyncio.run(go())
    assert sent == ["Ravi"] and first == "Sent to Ravi." and isinstance(second, ToolError)
    assert "Ravi" not in away.drafts_text()


def test_a_reply_sent_while_new_ones_are_drafted_is_not_held_again(tmp_path, monkeypatch):
    """The away check drafts for seconds. If he sends a held reply meanwhile, the check must not save it back as
    held, or it would be offered (and sent) a second time."""
    from jarvis import away
    monkeypatch.setattr(away, "STATE", tmp_path / "away.json")
    sent = []

    async def fake_send(to, text):
        sent.append(to)
        return f"Sent to {to}."
    import jarvis.tools.whatsapp as wa
    monkeypatch.setattr(wa, "whatsapp_send", fake_send)

    async def plain(row):
        return f"reply to {row['who']}"
    monkeypatch.setattr(away, "write_draft", plain)
    asyncio.run(away.set_away(True))
    asyncio.run(away.check(rows=[{"source": "whatsapp", "who": "Ravi", "texts": ["are you coming?"]}]))

    async def slow_draft(row):
        await away.send_draft(1)                      # he sends Ravi's reply while Asha's is being written
        return f"reply to {row['who']}"
    monkeypatch.setattr(away, "write_draft", slow_draft)
    asyncio.run(away.check(rows=[{"source": "whatsapp", "who": "Asha", "texts": ["call me"]}]))
    left = away.drafts_text()
    assert sent == ["Ravi"] and "Asha" in left and "Ravi" not in left


def test_old_held_replies_are_never_dropped_to_make_room(tmp_path, monkeypatch):
    from jarvis import away
    monkeypatch.setattr(away, "STATE", tmp_path / "away.json")
    drafts = [{"key": "held", "who": "Ravi", "source": "whatsapp", "draft": "x", "status": "held"}]
    drafts += [{"key": str(i), "who": "x", "source": "whatsapp", "draft": "x", "status": "sent"}
               for i in range(away.KEEP + 5)]
    away._save({"away": True, "drafts": drafts})
    kept = away._load()["drafts"]
    assert len(kept) == away.KEEP and kept[0]["key"] == "held"


def test_nothing_is_held_when_he_said_he_is_back_while_replies_were_written(tmp_path, monkeypatch):
    from jarvis import away
    monkeypatch.setattr(away, "STATE", tmp_path / "away.json")

    async def back_meanwhile(row):
        await away.set_away(False)
        return "late reply"
    monkeypatch.setattr(away, "write_draft", back_meanwhile)
    asyncio.run(away.set_away(True))
    assert asyncio.run(away.check(rows=[{"source": "whatsapp", "who": "Ravi", "texts": ["hi"]}])) == 0
    assert "No replies are waiting" in away.drafts_text()


def test_held_replies_have_a_hard_cap_too(tmp_path, monkeypatch):
    from jarvis import away
    monkeypatch.setattr(away, "STATE", tmp_path / "away.json")
    drafts = [{"key": str(i), "who": "x", "source": "whatsapp", "draft": "x", "status": "held"}
              for i in range(away.HARD_CAP + 20)]
    away._save({"away": True, "drafts": drafts})
    kept = away._load()["drafts"]
    assert len(kept) == away.HARD_CAP and kept[-1]["key"] == str(away.HARD_CAP + 19)


def test_a_message_whose_draft_was_trimmed_is_not_drafted_again(tmp_path, monkeypatch):
    from jarvis import away
    monkeypatch.setattr(away, "STATE", tmp_path / "away.json")

    async def plain(row):
        return "reply"
    monkeypatch.setattr(away, "write_draft", plain)
    first = {"source": "whatsapp", "who": "Ravi", "texts": ["old and still unread"]}
    asyncio.run(away.set_away(True))
    assert asyncio.run(away.check(rows=[first])) == 1
    d = away._load()
    d["drafts"][0]["status"] = "sent"                       # he answered it
    away._save(d)
    for i in range(away.KEEP + 3):                          # many more arrive and are handled
        asyncio.run(away.check(rows=[{"source": "whatsapp", "who": f"P{i}", "texts": [f"m{i}"]}]))
        d = away._load()
        d["drafts"][-1]["status"] = "sent"
        away._save(d)
    assert asyncio.run(away.check(rows=[first])) == 0       # still unread, still not offered again
