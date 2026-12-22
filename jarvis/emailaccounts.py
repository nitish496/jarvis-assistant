"""Extra mail accounts read over IMAP with an app password (Gmail, Outlook, Yahoo, iCloud, others).
Reading only: headers are fetched with PEEK, so nothing is marked read. The account list is in settings.json;
each password is in .env (mode 600), never sent back to the screen."""
from __future__ import annotations

import asyncio
import email
import imaplib
import json
import re
import ssl
from email.header import decode_header, make_header
from email.utils import parseaddr, parsedate_to_datetime

from jarvis import keystore, settings

HOSTS = {"gmail.com": "imap.gmail.com", "googlemail.com": "imap.gmail.com", "outlook.com": "outlook.office365.com",
         "hotmail.com": "outlook.office365.com", "live.com": "outlook.office365.com", "yahoo.com": "imap.mail.yahoo.com",
         "icloud.com": "imap.mail.me.com", "me.com": "imap.mail.me.com"}
SCAN = 25                    # newest unread messages looked at per account


def host_for(address: str) -> str:
    d = address.rsplit("@", 1)[-1].lower()
    return HOSTS.get(d, "imap." + d)


def _slug(address: str) -> str:
    return re.sub(r"[^A-Z0-9]+", "_", address.upper()).strip("_")


def accounts() -> list[dict]:
    try:
        return list(json.loads(settings.get("mail_accounts", "[]")))
    except Exception:
        return []


def _password(address: str) -> str:
    import os
    return os.environ.get("JARVIS_MAIL_PW_" + _slug(address), "")


def listing() -> list[dict]:
    """For the screen: no passwords, just whether one is saved."""
    return [{"email": a["email"], "host": a.get("host", ""), "has_password": bool(_password(a["email"]))} for a in accounts()]


def _login(address: str, password: str, host: str) -> imaplib.IMAP4_SSL:
    # Without a context of its own imaplib accepts any certificate, and the password would go to whoever answers.
    m = imaplib.IMAP4_SSL(host, timeout=20, ssl_context=ssl.create_default_context())
    m.login(address, password)
    return m


def test(address: str, password: str, host: str = "") -> str:
    """'' if the login works, else a short reason."""
    try:
        m = _login(address, password.replace(" ", ""), host or host_for(address))
        m.logout()
        return ""
    except imaplib.IMAP4.error:
        return "The server refused that password. Use an app password, not the normal one."
    except ssl.SSLCertVerificationError:
        return (f"The certificate of {host or host_for(address)} could not be verified, so the password was not sent. "
                "A mail server with a self-signed certificate cannot be used.")
    except Exception as e:  # noqa: BLE001
        return f"Could not reach {host or host_for(address)}: {type(e).__name__}"


def add(address: str, password: str, host: str = "") -> str:
    """Check the login, then save. Returns '' on success or the reason it failed."""
    address = (address or "").strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", address):
        return "That does not look like an email address."
    if not password.strip():
        return "Paste the app password."
    why = test(address, password, host)
    if why:
        return why
    keystore.write_env("JARVIS_MAIL_PW_" + _slug(address), password.replace(" ", ""))
    rest = [a for a in accounts() if a["email"] != address]
    rest.append({"email": address, "host": host or host_for(address)})
    settings.put("mail_accounts", json.dumps(rest))
    return ""


def remove(address: str) -> None:
    address = (address or "").strip().lower()
    keystore.write_env("JARVIS_MAIL_PW_" + _slug(address), "")
    settings.put("mail_accounts", json.dumps([a for a in accounts() if a["email"] != address]))


def _text(v) -> str:
    try:
        return " ".join(str(make_header(decode_header(v or ""))).split())
    except Exception:
        return " ".join(str(v or "").split())


def fetch_unread(acc: dict, scan: int = SCAN) -> list[dict]:
    """Newest unread messages of one account as plain fields (blocking: run it off the main loop)."""
    pw = _password(acc["email"])
    if not pw:
        return []
    m = _login(acc["email"], pw, acc.get("host") or host_for(acc["email"]))
    out = []
    try:
        m.select("INBOX", readonly=True)
        typ, data = m.search(None, "UNSEEN")
        ids = (data[0].split() if typ == "OK" and data and data[0] else [])[-scan:]
        for n in reversed(ids):
            typ, msg = m.fetch(n, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE MESSAGE-ID)])")
            if typ != "OK" or not msg or not isinstance(msg[0], tuple):
                continue
            h = email.message_from_bytes(msg[0][1])
            name, address = parseaddr(_text(h.get("From")))
            when, at = "", None
            try:
                sent = parsedate_to_datetime(h.get("Date"))
                when, at = sent.strftime("%a %d %b %H:%M"), sent.timestamp()
            except Exception:
                pass
            # No Message-ID: no id. The number here is only the mail's place in the inbox, and a later mail gets the
            # same one after a deletion. Callers then tell mails apart by sender, subject and date.
            out.append({"id": (h.get("Message-ID") or "").strip(), "sender": name or address,
                        "address": address, "subject": _text(h.get("Subject")), "date": when, "account": acc["email"],
                        "at": at})
    finally:
        try:
            m.logout()
        except Exception:
            pass
    return out


async def rows() -> list[dict]:
    """Unread mail from every saved account, shaped like the Mail app's rows. A broken account is skipped."""
    from jarvis.tools.mail import judge
    loop = asyncio.get_running_loop()
    result = []
    for acc in accounts():
        try:
            got = await loop.run_in_executor(None, fetch_unread, acc)
        except Exception as e:  # noqa: BLE001
            print(f"[mail] {acc.get('host') or 'extra account'} skipped: {type(e).__name__}")
            continue
        for r in got:
            score, why = judge(r["sender"], r["address"], r["subject"])
            # X1, X2, ... across all these accounts: never mistaken for an inbox number or the university's U1
            result.append({"n": f"X{len(result) + 1}", **r, "uni": False, "score": score, "why": why})
    return result
