"""Extra mail accounts over IMAP: login check, password kept out of the list, headers peeked, rows judged."""
import asyncio
import imaplib
import json

from jarvis import config, emailaccounts, keystore, settings

RAW = (b"From: Registrar <office@uni.edu>\r\nSubject: Fee payment due tomorrow\r\nDate: Fri, 20 Nov 2026 08:00:00 +0000\r\n"
       b"Message-ID: <abc@uni.edu>\r\n\r\n")


class FakeIMAP:
    ok = True
    instances = []

    def __init__(self, host, timeout=None, ssl_context=None):
        self.host, self.fetched, self.readonly = host, [], None
        FakeIMAP.instances.append(self)

    def login(self, u, p):
        if not FakeIMAP.ok or p != "goodpassword1234":
            raise imaplib.IMAP4.error("auth failed")

    def select(self, box, readonly=False):
        self.readonly = readonly
        return "OK", [b"2"]

    def search(self, *_):
        return "OK", [b"1 2"]

    def fetch(self, n, what):
        self.fetched.append(what)
        return "OK", [(b"1 (BODY[HEADER.FIELDS])", RAW), b")"]

    def logout(self):
        pass


def _setup(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "SETTINGS_FILE", tmp_path / "s.json")
    monkeypatch.setattr(keystore, "ENV", tmp_path / ".env")
    monkeypatch.setattr(imaplib, "IMAP4_SSL", FakeIMAP)
    FakeIMAP.ok, FakeIMAP.instances = True, []


def test_host_guess():
    assert emailaccounts.host_for("a@gmail.com") == "imap.gmail.com"
    assert emailaccounts.host_for("a@hotmail.com") == "outlook.office365.com"
    assert emailaccounts.host_for("a@college.edu") == "imap.college.edu"


def test_add_checks_login_and_hides_password(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    assert "refused" in emailaccounts.add("me@gmail.com", "wrong")
    assert emailaccounts.accounts() == []
    assert emailaccounts.add("Me@Gmail.com", "good password 1234") == ""      # spaces in app passwords are dropped
    lst = emailaccounts.listing()
    assert lst == [{"email": "me@gmail.com", "host": "imap.gmail.com", "has_password": True}]
    assert "goodpassword" not in json.dumps(lst) and "goodpassword" not in (tmp_path / "s.json").read_text()
    assert "goodpassword1234" in (tmp_path / ".env").read_text()


def test_bad_address_and_empty_password(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    assert "email address" in emailaccounts.add("nope", "x")
    assert "app password" in emailaccounts.add("a@b.com", "  ")


def test_fetch_peeks_and_is_readonly(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    emailaccounts.add("me@gmail.com", "goodpassword1234")
    got = emailaccounts.fetch_unread(emailaccounts.accounts()[0])
    assert len(got) == 2 and got[0]["subject"] == "Fee payment due tomorrow" and got[0]["sender"] == "Registrar"
    inst = FakeIMAP.instances[-1]
    assert inst.readonly is True and all("PEEK" in w for w in inst.fetched)


def test_rows_are_judged(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    emailaccounts.add("me@gmail.com", "goodpassword1234")
    rows = asyncio.run(emailaccounts.rows())
    assert rows and rows[0]["score"] >= 2 and rows[0]["account"] == "me@gmail.com"


def test_broken_account_is_skipped(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    emailaccounts.add("me@gmail.com", "goodpassword1234")
    FakeIMAP.ok = False
    assert asyncio.run(emailaccounts.rows()) == []


def test_remove_clears_password(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path)
    emailaccounts.add("me@gmail.com", "goodpassword1234")
    emailaccounts.remove("ME@gmail.com")
    assert emailaccounts.accounts() == [] and "goodpassword" not in (tmp_path / ".env").read_text()
