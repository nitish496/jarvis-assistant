"""Reading university mail: the preview from Gmail's feed, opening the real message in Gmail, and never Gmail's print page."""
import asyncio
from pathlib import Path

import pytest

from jarvis import config
from jarvis.tools import mail, registry

FEED = """<feed><fullcount>3</fullcount>
<entry><title>Summer Internship Registration</title><summary>Dear students, registration for the internship opens on Monday</summary>
<issued>2026-11-20T10:00:00Z</issued><id>tag:gmail.google.com,2004:1850000000000000001</id>
<author><name>Placement Office</name><email>pat@example.edu</email></author></entry>
<entry><title>Final call for CodeVita</title><summary>Last date to register is tomorrow</summary>
<issued>2026-11-20T09:00:00Z</issued><id>tag:gmail.google.com,2004:1850000000000000002</id>
<author><name>Placement Cell</name><email>cell@example.edu</email></author></entry></feed>"""


@pytest.fixture(autouse=True)
def _uni(monkeypatch):
    monkeypatch.setattr(config, "UNI_MAIL", "me@student.example.edu")
    monkeypatch.setattr(config, "UNI_DOMAINS", ["example.edu"])
    _, rows = mail.parse_feed(FEED)
    monkeypatch.setattr(mail, "_uni_cache", list(rows))

    async def no_safari(*a, **k):
        raise AssertionError("Safari or the Mail app must not be touched in this test")
    monkeypatch.setattr(registry, "osa", no_safari)


def run(c):
    return asyncio.run(c)


def test_the_feed_keeps_the_preview_line():
    _, rows = mail.parse_feed(FEED)
    assert rows[0]["summary"].startswith("Dear students") and rows[1]["n"] == "U2"


def test_reading_a_u_number_gives_sender_subject_date_and_preview_without_opening_anything():
    out = run(mail.read_mail("U1"))
    assert "From: Placement Office" in out and "Subject: Summer Internship Registration" in out
    assert "Preview: Dear students, registration for the internship opens" in out and "open_uni_mail" in out
    assert "u2" and "Final call" in run(mail.read_mail("u2"))             # lower case works too


def test_a_missing_number_is_said_plainly():
    with pytest.raises(Exception) as e:
        run(mail.read_mail("U99"))
    assert "U99" in str(e.value)


def test_search_falls_through_to_the_university_inbox_when_the_mail_app_is_slow_or_empty(monkeypatch):
    for answer in ((124, "timed out"), (0, "NOTFOUND")):
        async def mailapp(script, timeout=30, answer=answer):
            return answer
        monkeypatch.setattr(registry, "osa", mailapp)
        assert "Subject: Final call for CodeVita" in run(mail.read_mail(search="codevita"))


def test_nothing_anywhere_is_an_honest_error_and_a_slow_mail_app_is_reported(monkeypatch):
    async def mailapp(script, timeout=30):
        return 0, "NOTFOUND"
    monkeypatch.setattr(registry, "osa", mailapp)
    with pytest.raises(Exception) as e:
        run(mail.read_mail(search="zebra"))
    assert "No recent mail matches zebra" in str(e.value)

    async def slow(script, timeout=30):
        return 124, "timed out"
    monkeypatch.setattr(registry, "osa", slow)
    with pytest.raises(Exception) as e:
        run(mail.read_mail(search="zebra"))
    assert "timed out" in str(e.value) or "did not answer" in str(e.value)


def test_open_uni_mail_opens_that_message_on_the_university_account(monkeypatch):
    opened = []

    async def fake_open(url, *a, **k):
        opened.append(url)
    from jarvis import tabs
    monkeypatch.setattr(tabs, "open_page", fake_open)
    out = run(mail.open_uni_mail("U1"))
    assert opened == [f"https://mail.google.com/mail/u/me@student.example.edu/#all/{format(1850000000000000001, 'x')}"]
    assert "Opened U1" in out
    with pytest.raises(Exception):
        run(mail.open_uni_mail("U42"))


def test_open_gmail_university_means_the_university_address(monkeypatch):
    opened = []

    async def fake_open(url, *a, **k):
        opened.append(url)
    from jarvis import tabs
    monkeypatch.setattr(tabs, "open_page", fake_open)
    out = run(mail.open_gmail("university"))
    assert opened == ["https://mail.google.com/mail/u/?authuser=me@student.example.edu"] and "Opened Gmail on" in out


def test_gmails_print_page_is_never_used():
    src = Path(mail.__file__).read_text(encoding="utf-8")
    assert "view=pt" not in src and "v=pt" not in src and "view=om" not in src


def test_the_tools_are_registered_with_the_right_words():
    assert "open_uni_mail" in registry.REGISTRY
    assert "U6" in registry.REGISTRY["read_mail"].description and "print" in registry.REGISTRY["read_mail"].description
