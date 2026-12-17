"""Prepared work: drafts are written in the background, wait for approval, and only send when approved."""
import asyncio

import pytest

from jarvis import brain as B
from jarvis import prepared
from jarvis.core import hub
from jarvis.tools import mail


@pytest.fixture(autouse=True)
def _own_file(tmp_path, monkeypatch):
    monkeypatch.setattr(prepared, "FILE", tmp_path / "prepared.json")
    monkeypatch.setattr(prepared, "_publish", lambda: None)
    monkeypatch.setattr(hub, "say", lambda *a, **k: None)
    monkeypatch.setattr(hub, "activity", lambda *a, **k: None)
    yield


def test_only_people_get_a_reply_draft():
    assert prepared.needs_reply({"address": "dean@example.edu", "sender": "Dean"})
    assert not prepared.needs_reply({"address": "no-reply@accounts.google.com", "sender": "Google"})
    assert not prepared.needs_reply({"address": "news@shop.com", "sender": "Newsletter"})


def test_a_draft_waits_until_approved_and_then_sends(monkeypatch):
    sent = []

    async def fake_send(sender="", subject="", body="", message_id=""):
        sent.append((sender, subject, body))
        return "Reply sent."
    monkeypatch.setattr(mail, "send_reply", fake_send)
    item = prepared.add("mail_reply", "Reply to Dean", "Dear Dean, thank you.", sender="Dean", subject="Fee due")
    assert [x["id"] for x in prepared.open_items()] == [item["id"]] and sent == []   # nothing sent yet
    out = asyncio.run(prepared.approve(item["id"]))
    assert out == "Reply sent." and sent == [("Dean", "Fee due", "Dear Dean, thank you.")]
    assert prepared.open_items() == []


def test_dismiss_throws_the_draft_away_and_sends_nothing(monkeypatch):
    async def boom(**kw):
        raise AssertionError("must not send")
    monkeypatch.setattr(mail, "send_reply", boom)
    item = prepared.add("mail_reply", "x", "body", sender="A", subject="B")
    assert prepared.dismiss(item["id"]) and prepared.open_items() == []


def test_failed_send_stays_waiting(monkeypatch):
    async def fail(**kw):
        raise mail.ToolError("Mail is not answering.")
    monkeypatch.setattr(mail, "send_reply", fail)
    item = prepared.add("mail_reply", "x", "body", sender="A", subject="B")
    assert "could not send" in asyncio.run(prepared.approve(item["id"]))
    assert [x["id"] for x in prepared.open_items()] == [item["id"]]


def test_draft_is_written_by_a_silent_writer_with_no_tools(monkeypatch):
    seen = {}

    class Writer:
        _talk_only = False
        _parts = []

        async def _chat(self, goal):
            seen["goal"] = goal
            self._parts = ["Dear Dean,", "Thank you for the notice. Alex"]
    w = Writer()
    monkeypatch.setattr(hub, "spawn_agent", lambda note: w)
    from jarvis.tools import mail

    async def text(mid, limit=2500):
        return "Please pay the fee by Friday." if mid == "<m1@example.edu>" else ""
    monkeypatch.setattr(mail, "message_text", text)
    monkeypatch.setattr(mail, "_running", _mail_open)          # (pass 15: Mail must be open)
    row = {"id": "<m1@example.edu>", "sender": "Dean", "subject": "Fee due", "address": "dean@example.edu",
           "date": "today"}
    asyncio.run(prepared._draft_mail_reply(row))
    item = prepared.open_items()[0]
    assert w._talk_only is True and "Fee due" in seen["goal"]
    assert "Please pay the fee by Friday." in seen["goal"]          # the writer sees the mail itself
    assert item["body"].startswith("Dear Dean,") and item["sender"] == "Dean" and item["state"] == "awaiting"


def test_no_draft_without_a_writer(monkeypatch):
    monkeypatch.setattr(hub, "spawn_agent", None)
    asyncio.run(_prepare([{"sender": "Dean", "subject": "x", "address": "d@v.edu"}]))
    assert prepared.open_items() == []


async def _prepare(rows):
    prepared.prepare_for(rows)
    await asyncio.sleep(0)


def test_voice_sends_or_dismisses_the_latest_draft(monkeypatch):
    sent = []

    async def fake_send(sender="", subject="", body="", message_id=""):
        sent.append(body)
        return "Reply sent."
    monkeypatch.setattr(mail, "send_reply", fake_send)
    spoken = []

    class H:
        async def _reply_short(self, text):
            spoken.append(text)
    h = H()
    a = prepared.add("mail_reply", "a", "first", sender="A", subject="s")
    b = prepared.add("mail_reply", "b", "second", sender="B", subject="t")
    assert asyncio.run(B.Brain._fast_path(h, "send the draft")) is True
    assert sent == ["second"] and prepared.open_items()[0]["id"] == a["id"]
    assert asyncio.run(B.Brain._fast_path(h, "dismiss the draft")) is True
    assert prepared.open_items() == [] and "Dismissed" in spoken[-1]


def test_sign_off_uses_the_name_from_settings(monkeypatch):
    from jarvis import config, prepared
    monkeypatch.setattr(config, "USER_NAME", "Sam")
    assert "Sign off with 'Sam'." in prepared.note()
    monkeypatch.setattr(config, "USER_NAME", "")
    assert "without a name" in prepared.note() and "{signoff}" not in prepared.note()


def test_approving_twice_at_once_sends_the_reply_once(monkeypatch):
    """Approve on the dashboard and 'send it' by voice while the Mail app is still sending: one mail, not two."""
    sent = []

    async def slow_send(sender="", subject="", body="", message_id=""):
        sent.append(body)
        await asyncio.sleep(0.05)
        return "Reply sent."
    monkeypatch.setattr(mail, "send_reply", slow_send)
    item = prepared.add("mail_reply", "x", "body", sender="A", subject="B")

    async def both():
        return await asyncio.gather(prepared.approve(item["id"]), prepared.approve(item["id"]))
    outs = asyncio.run(both())
    assert sent == ["body"]
    assert "Reply sent." in outs and prepared.open_items() == []


def test_old_drafts_still_waiting_are_never_dropped():
    first = prepared.add("reply", "Dean", "an old draft")
    for i in range(prepared.KEEP + 5):
        x = prepared.add("reply", f"n{i}", "b")
        prepared.dismiss(x["id"])
    assert any(x["id"] == first["id"] for x in prepared.open_items())
    assert len(prepared._load()) == prepared.KEEP


async def _mail_open(app):
    return True
