"""Second round of fixes to the tools: a yes is for exactly what was shown, Return in a browser chat asks, titles open
without a question. No real apps, phone, browser or network."""
import asyncio
import errno
import json
import pathlib
import shutil
import sqlite3
import subprocess
import sys

import pytest

import jarvis.tools  # noqa: F401  (registers every tool)
from jarvis import approvals, away, glow_control, prepared, standing, store, tasks
from jarvis.core import hub
from jarvis.tools import android, apps, ax, browser, inbox, mail, registry, screen, whatsapp
from jarvis.tools.registry import REGISTRY, ToolError

P = "@s.whatsapp.net"
NODE = shutil.which("node")


def run(c):
    return asyncio.run(c)


class World:
    front, url, title, focus, answer, on_ask = "safari", "", "", ("", "", ""), True, None

    def __init__(self):
        self.asked, self.details, self.did = [], [], []


@pytest.fixture
def w(monkeypatch, tmp_path):
    m = World()

    async def ask(summary, tool="", timeout=60.0, detail=""):
        m.asked.append(summary)
        m.details.append(detail)
        if m.on_ask:
            m.on_ask()
        return m.answer

    def sh_sync(args, timeout, cmd):
        s = " ".join(args)
        return 0, m.front if "frontmost" in s else m.url if "URL of" in s else m.title if "name of front window" in s else ""

    async def osa(script, timeout=10.0):
        m.did.append(script)
        return 0, ""
    real = asyncio.sleep
    monkeypatch.setattr(asyncio, "sleep", lambda s, *a: real(0))
    monkeypatch.setattr(registry, "_sh_sync", sh_sync)
    monkeypatch.setattr(registry, "osa", osa)
    monkeypatch.setattr(ax, "keyboard_focus", lambda: m.focus)
    monkeypatch.setattr(hub, "ask_permission", ask)
    monkeypatch.setattr(hub, "capabilities", {})
    monkeypatch.setattr(approvals, "FILE", tmp_path / "approvals.json")
    monkeypatch.setattr(away, "STATE", tmp_path / "away.json")
    monkeypatch.setattr(glow_control, "on", lambda *a, **k: None)
    monkeypatch.setattr(glow_control, "off", lambda *a, **k: None)
    registry._recent.clear()
    yield m
    registry._recent.clear()


# ---------------------------------------------------------------- V1 / V2: held replies
def _held(who, draft="reply", **k):
    return {"source": "whatsapp", "who": who, "texts": ["hi"], "draft": draft, "key": "k" + who, "status": "held", **k}


@pytest.fixture
def sent(monkeypatch):
    out = []

    async def wa(to, text, jid=""):
        out.append((to, text))
        return "sent"

    async def none():
        return []
    monkeypatch.setattr(whatsapp, "whatsapp_send", wa)
    monkeypatch.setattr(away, "gather", none)
    return out


def test_a_number_is_never_given_to_another_reply(w, sent):
    away._save({"away": True, "drafts": [_held("Ravi")]})
    run(away.drop_draft(1))
    run(away.set_away(False))
    run(away.set_away(True))
    d = away._load()
    d["drafts"].append(_held("Boss"))
    away._save(d)
    assert "2. Boss" in away.drafts_text()


def test_the_yes_is_for_the_reply_that_was_shown(w, sent):
    away._save({"away": True, "drafts": [_held("Ravi")]})
    w.on_ask = lambda: away.STATE.write_text(json.dumps({"away": True, "drafts": [_held("Boss", num=1)]}))
    ok, out = run(registry.execute("send_draft", {"number": 1}))
    assert not ok and sent == [] and "another reply" in out


def test_the_held_reply_question_shows_everything(w, sent):
    text = "A" * 130 + " and the code is 4321"
    away._save({"away": True, "drafts": [_held("Ravi", text)]})
    assert run(registry.execute("send_draft", {"number": 1, "key": "forged"}))[0]
    assert text in w.details[0] and "to: Ravi" in w.details[0] and "more characters" in w.asked[0]
    assert sent == [("Ravi", text)]


# ---------------------------------------------------------------- V3: Return in a chat or mail page
CHATS = ["https://web.whatsapp.com/", "https://www.instagram.com/direct/t/1/", "https://www.messenger.com/t/1",
         "https://web.telegram.org/k/", "https://app.slack.com/client/T1/C1", "https://discord.com/channels/1/2",
         "https://teams.microsoft.com/v2/", "https://mail.google.com/mail/u/0/#inbox?compose=new",
         "https://outlook.office.com/mail/", "https://x.com/messages/1-2", "https://www.linkedin.com/messaging/thread/1/"]
PLAIN = ["https://www.google.com/search?q=web.whatsapp.com", "https://www.instagram.com/", "https://x.com/home",
         "https://chatgpt.com/", "https://slack.example.com.shop.example/", "https://www.youtube.com/", ""]


@pytest.mark.parametrize("front", ["safari", "google chrome", "arc"])
def test_return_in_a_chat_page_asks(w, front):
    w.front, w.answer = front, False
    keys = REGISTRY["press_keys"]
    for w.url in CHATS:
        assert keys.must_ask({"keys": "return"}), w.url
        assert keys.must_ask({"keys": "space"}) and REGISTRY["type_text"].must_ask({"text": " "})      # Tab, then Space
        assert not keys.must_ask({"keys": "tab"}) and not REGISTRY["type_text"].must_ask({"text": "hi there"})
        assert not keys.must_ask({"keys": "shift+return"})                                             # a new line
    for w.url in PLAIN:
        assert not keys.must_ask({"keys": "return"}) and not keys.must_ask({"keys": "space"}), w.url


def test_a_search_box_and_a_space_in_a_message_are_free(w):
    w.url, keys = CHATS[0], REGISTRY["press_keys"]
    for w.focus in (("safari", "AXSearchField", ""), ("google chrome", "AXTextField", "address and search bar text field"),
                    ("safari", "AXTextField", "search or start a new chat text field")):
        assert not keys.must_ask({"keys": "return"})
    w.focus = ("safari", "AXTextArea", "message to job-search text entry area")
    assert keys.must_ask({"keys": "return"}) and not keys.must_ask({"keys": "space"})


def test_firefox_is_told_by_its_window_title(w):
    w.front, w.title = "firefox", "(2) WhatsApp — Mozilla Firefox"
    assert REGISTRY["press_keys"].must_ask({"keys": "return"})
    w.title = "Cats — Mozilla Firefox"
    assert not REGISTRY["press_keys"].must_ask({"keys": "return"})


def test_the_yes_is_for_the_page_that_was_in_front(w):
    w.url = "https://www.instagram.com/direct/t/1/"
    w.on_ask = lambda: setattr(w, "url", "https://www.instagram.com/direct/t/2/")
    ok, out = run(registry.execute("press_keys", {"keys": "return"}))
    assert not ok and w.did == [] and "another page" in out and "direct/t/1/" in w.details[0]
    w.url, w.on_ask = "https://mail.google.com/mail/u/0/#inbox", lambda: setattr(w, "url", w.url + "?compose=1")
    assert run(registry.execute("press_keys", {"keys": "return"}))[0] and len(w.did) == 1


# ---------------------------------------------------------------- V4 / V12 / V13: mail
def test_an_empty_first_field_does_not_move_the_others():
    code, out = registry._sh_sync([sys.executable, "-c", r"print('\x1fSam\x1f<1@example.com>\x1e')"], 10, None)
    assert (code, out) == (0, "\x1fSam\x1f<1@example.com>\x1e")
    assert registry._sh_sync([sys.executable, "-c", r"print('  a  \n')"], 10, None) == (0, "a")


def _mail(monkeypatch, *rows):
    scripts = []

    async def osa(script, timeout=0):
        scripts.append(script)
        if "set hits to" in script and "TO " in script:
            return 0, "TO " + rows[0][3]
        if "repeat with m in hits" in script:
            return 0, "".join("\x1f".join(r) + "\x1e" for r in rows)
        return 0, f"{rows[0][0]}\x1f{rows[0][1]}"
    monkeypatch.setattr(registry, "osa", osa)
    return scripts


SAM = "Sam Rao <sam@example.com>"


def test_a_mail_without_a_subject_is_the_one_answered(w, monkeypatch):
    scripts = _mail(monkeypatch, ("", SAM, "<1@example.com>", SAM), ("Old", SAM, "<0@example.com>", SAM))
    ok, out = run(registry.execute("send_reply", {"sender": "Sam", "body": "ok"}))
    assert ok and '"<1@example.com>"' in scripts[-1] and out.startswith(f"Reply sent to {SAM}")
    assert "another address" not in w.asked[0]


def test_the_question_says_when_the_answer_goes_to_somebody_else(w, monkeypatch):
    _mail(monkeypatch, ("Lab", SAM, "<1@example.com>", "Sam <other@example.org>"))
    run(registry.execute("send_reply", {"sender": "Sam", "body": "ok"}))
    away._save({"away": True, "drafts": [{**_held("Sam Rao"), "source": "mail", "subject": "Lab", "id": "<1@example.com>",
                                          "address": "sam@example.com"}]})
    run(registry.execute("send_draft", {"number": 1}))
    assert len(w.asked) == 2 and all("other@example.org" in q for q in w.asked) and "other@example.org" in w.details[1]
    assert mail._elsewhere("Sam <SAM@example.com>", SAM) == "" == mail._elsewhere("missing value", SAM)
    assert mail._elsewhere("notsam@example.com", SAM) == "notsam@example.com"


def test_a_prepared_reply_that_goes_elsewhere_is_said_first(w, monkeypatch, tmp_path):
    monkeypatch.setattr(prepared, "FILE", tmp_path / "prepared.json")
    scripts = _mail(monkeypatch, ("Lab", SAM, "<1@example.com>", "other@example.org"))
    item = prepared.add("mail_reply", "Reply to Sam", "ok", sender="Sam Rao", subject="Lab", address="sam@example.com",
                        message_id="<1@example.com>")
    assert "other@example.org" in run(prepared.approve(item["id"])) and not any("send r" in s for s in scripts)
    assert "Reply sent" in run(prepared.approve(item["id"])) and sum("send r" in s for s in scripts) == 1


def test_a_copied_message_id_is_not_enough(w, monkeypatch):
    scripts = _mail(monkeypatch, ("Lab", SAM, "<1@example.com>", SAM))
    run(mail.send_reply(SAM, "Lab", "ok", message_id="<1@example.com>"))
    run(mail.trash_mail(SAM, "Lab", message_id="<1@example.com>"))
    assert all('message id is "<1@example.com>" and sender contains "sam@example.com"' in s for s in scripts)


# ---------------------------------------------------------------- V5 / V11: the phone
@pytest.fixture
def phone(monkeypatch):
    calls, state = [], {"labels": []}

    async def adb(*args, timeout=15.0):
        calls.append(args)
        if args == ("devices",):
            return "List\nABC\tdevice\n"
        if args[-2:] == ("cat", "/sdcard/jarvis_ui.xml"):
            return "<hierarchy>" + "".join(f'<node text="{t}" bounds="[0,{i}00][20,{i}50]"/>'
                                           for i, t in enumerate(state["labels"])) + "</hierarchy>"
        return ""
    monkeypatch.setattr(android, "_adb", adb)
    return calls, state


def test_a_line_break_typed_on_the_phone_is_not_enter(phone):
    run(android.phone_type("hello\r\nworld\n"))
    assert phone[0][-1][-1] == "hello%sworld"


@pytest.mark.parametrize("label", ["Book ride", "Book Auto", "Request ride", "Book any Auto", "Donate", "Donate now", "Submit",
                                   "Post", "Book", "Book tickets", "Request UberGo", "Move 2 items to bin"])
def test_rides_and_donations_ask_on_the_phone(label):
    assert REGISTRY["phone_tap"].must_ask({"text": label})


@pytest.mark.parametrize("label", ["Posts", "Book Club", "Facebook", "My bookings", "Booking history", "Request a feature", "Rides"])
def test_other_taps_stay_free(label):
    assert not REGISTRY["phone_tap"].must_ask({"text": label})


def test_the_phone_question_shows_the_whole_button_and_taps_only_that(w, phone):
    calls, state = phone
    state["labels"] = ["Pay ₹4,999 to Shop"]
    assert run(registry.execute("phone_tap", {"text": "pay"}))[0] and "Pay ₹4,999 to Shop" in w.asked[0]
    w.on_ask = lambda: state.update(labels=["Pay ₹4,999 to Shop and delete account"])
    taps = len([c for c in calls if "tap" in c])
    assert not run(registry.execute("phone_tap", {"text": "pay"}))[0]
    assert len([c for c in calls if "tap" in c]) == taps


# ---------------------------------------------------------------- V6: the yes is for the control that was shown
@pytest.fixture
def page(monkeypatch):
    ran = []

    async def run_js(js):
        ran.append(js)
        return "clicked"
    monkeypatch.setattr(browser, "_run_js", run_js)
    browser.LAST_CONTROLS.clear()
    yield ran
    browser.LAST_CONTROLS.clear()


def test_a_number_that_means_something_else_after_the_yes_is_not_clicked(w, page):
    browser.LAST_CONTROLS.update({5: "Pay now"})
    w.on_ask = lambda: browser.LAST_CONTROLS.update({5: "Delete account"})
    ok, out = run(registry.execute("browser_click", {"index": 5}))
    assert w.asked == ["Clicking Pay now"] and not ok and page == [] and "read again" in out


def test_the_question_names_the_numbered_control_not_other_words(w, page):
    browser.LAST_CONTROLS.update({5: "Pay now"})
    assert run(registry.execute("browser_click", {"index": 5, "target": "Next page"}))[0]
    assert w.asked == ["Clicking Pay now"]


def test_the_task_and_the_standing_job_in_the_question_are_the_ones_removed(w, monkeypatch, tmp_path):
    monkeypatch.setattr(tasks.config, "TASKS_FILE", tmp_path / "tasks.json")
    a = tasks.add_task("Buy milk and bread")
    w.on_ask = lambda: (tasks.delete_task(a["id"]), tasks.add_task("Buy milk for the party"))
    assert not run(registry.execute("delete_task", {"task": "milk"}))[0]
    assert "Buy milk and bread" in w.asked[0] and [t["title"] for t in tasks.list_tasks()] == ["Buy milk for the party"]
    jobs = [{"id": "a", "goal": "Watch the price of a very long named camera lens in three shops and tell me", "every_hours": 1}]
    gone = []
    monkeypatch.setattr(standing, "list_standing", lambda: jobs)
    monkeypatch.setattr(standing, "remove", lambda i: gone.append(i) or True)
    w.on_ask = None
    assert run(registry.execute("remove_standing_job", {"goal": "price"}))[0] and gone == ["a"]
    assert jobs[0]["goal"] in w.asked[-1]


# ---------------------------------------------------------------- V7 / V8: words on the screen and on the page
@pytest.fixture
def clicks(monkeypatch):
    done, state = [], {"label": ""}

    async def none(*a, **k):
        return None

    async def locate(target):
        return 1.0, 2.0, state["label"]
    monkeypatch.setattr(ax, "find_control", lambda t, pid=None: None)
    monkeypatch.setattr(ax, "find_menu_item", lambda p, pid=None: p.split(">")[-1].strip())
    monkeypatch.setattr(ax, "label", lambda e: str(e))
    monkeypatch.setattr(ax, "press", lambda e: done.append(e) or True)
    monkeypatch.setattr(screen, "find_text", none)
    monkeypatch.setattr(screen, "_ax_find", none)
    monkeypatch.setattr(screen, "locate", locate)
    monkeypatch.setattr(screen, "_click", lambda x, y, *a: done.append(state["label"]))
    return done, state


@pytest.mark.parametrize("path", ["File > Move to Bin", "Finder > Empty Bin…", "Message > Move to Trash", "Edit > Move 3 Items to Bin"])
def test_the_bin_is_the_trash(w, clicks, path):
    w.front, w.answer = "finder", False
    assert not run(registry.execute("click_menu", {"path": path}))[0] and len(w.asked) == 1 and clicks[0] == []
    w.answer = True
    registry._recent.clear()
    assert run(registry.execute("click_menu", {"path": path}))[0] and len(clicks[0]) == 1
    assert browser.risky("Move to bin") and REGISTRY["click_on_screen"].must_ask({"target": "Move to Bin"})


@pytest.mark.parametrize("inp, label", [
    ({"target": "the first video"}, "How to install Python on Mac"),
    ({"target": "the first mail"}, "Your order has shipped"),
    ({"target": "the second song"}, "Empty Room - Post Malone"),
    ({"target": "the third search result"}, "Best way to send money abroad"),
    ({"target": "the mail 'Your order has shipped'", "exact_text": "Your order has shipped"}, "Your order has shipped"),
    ({"target": 'the video "How to install Python on Mac"'}, "How to install Python on Mac"),
    ({"target": "the video called How to install Python on Mac"}, "How to install Python on Mac"),
    ({"target": "How to install Python on Mac"}, "How to install Python on Mac"),
])
def test_a_title_opens_without_a_question(w, clicks, inp, label):
    clicks[1]["label"] = label
    ok, out = run(registry.execute("click_on_screen", inp))
    assert ok and clicks[0] == [label] and w.asked == [], out


@pytest.mark.parametrize("inp", [
    {"target": "the blue Place order button at the bottom"}, {"target": "the trash icon beside the first mail"},
    {"target": "Delete the first mail"}, {"target": "the first mail", "exact_text": "Delete"}, {"target": "Yes, delete everything now"},
    {"target": "the button to send the message"}, {"target": "the first result", "exact_text": "Buy now"}, {"target": "Donate"},
    {"target": "the message box send icon"}, {"target": "Pay ₹499"}, {"target": "Proceed to pay ₹499 with UPI now"},
])
def test_buttons_still_ask(w, inp):
    assert REGISTRY["click_on_screen"].must_ask(inp)


@pytest.mark.parametrize("target, label", [
    ("the first video", "Buy now"), ("the first mail", "Delete"), ("the blue thing", "Total ₹450 for two items: Place order"),
    ("Continue", "Continue to payment"), ("the last row", "Review your basket and place order"),
    ("the video called How to install Python", "Install"), ("the video called How to install Python", "")])
def test_a_button_found_under_other_words_is_refused(w, clicks, target, label):
    clicks[1]["label"] = label
    ok, out = run(registry.execute("click_on_screen", {"target": target}))
    assert not ok and clicks[0] == [] and w.asked == [] and label[:20] in out


DOM = """class El{constructor(o){Object.assign(this,{tagName:'A',innerText:'',title:'',value:'',attrs:{}},o);}
getAttribute(k){return k in this.attrs?this.attrs[k]:null} getBoundingClientRect(){return {width:100,height:20}}
scrollIntoView(){} click(){this.clicked=true}}
const location={hostname:'a.example',port:''};"""


@pytest.mark.skipif(not NODE, reason="needs node")
@pytest.mark.parametrize("asked, label, res", [
    ({"target": "how to order"}, "How to order pizza like a local", "clicked"), ({"target": "your order"}, "Your order has shipped", "clicked"),
    ({"target": "continue"}, "Continue to payment", "risky"), ({"target": "malone"}, "Room - Post Malone", "clicked"),
    ({"target": "confirm"}, "Confirm and delete account", "risky"), ({"target": "place order"}, "Place order", "clicked"),
    ({"target": "basket"}, "Review basket and place order now please ₹90", "risky"),
    ({"index": 1}, "Pay now", "clicked"), ({"index": 1}, "How to pay less tax in India", "clicked")])
def test_the_page_script_tells_a_title_from_a_button(page, asked, label, res):
    browser.LAST_CONTROLS[1] = label
    run(browser.browser_click(**asked))
    src = (f"{DOM}const e=new El({{innerText:{json.dumps(label)}}});"
           "const document={querySelectorAll:s=>[e],querySelector:s=>e};" f"console.log({page[0]});console.log(!!e.clicked)")
    out = subprocess.run([NODE, "-e", src], capture_output=True, text=True, timeout=20)
    assert out.returncode == 0, out.stderr
    said, clicked = out.stdout.split("\n")[:2]
    assert said.startswith(res) and clicked == str(res == "clicked").lower()


def test_page_titles_do_not_ask_and_page_buttons_do(page):
    t = REGISTRY["browser_click"]
    browser.LAST_CONTROLS.update({1: "How to order pizza like a local", 2: "Place your order"})
    assert not t.must_ask({"index": 1}) and t.must_ask({"index": 2}) and t.must_ask({"index": 3})


# ---------------------------------------------------------------- V9 / V10: WhatsApp
@pytest.fixture
def wa_db(tmp_path, monkeypatch):
    def make(*rows):
        db = tmp_path / "wa.sqlite"
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE ZWACHATSESSION (ZPARTNERNAME TEXT, ZCONTACTJID TEXT, ZREMOVED INTEGER, ZLASTMESSAGEDATE REAL)")
        con.executemany("INSERT INTO ZWACHATSESSION VALUES (?, ?, 0, ?)", [(n, j, i) for i, (n, j) in enumerate(rows)])
        con.commit()
        con.close()
        monkeypatch.setattr(inbox, "WA_DB", db)
    return make


def test_a_hidden_number_chat_opens_by_its_listed_number(wa_db):
    wa_db(("Ravi", "9111112222" + P), ("Ravi", "111@lid"))
    chat = whatsapp.find_chat("Ravi", jid="111@lid")
    assert (chat.digits, chat.twins) == ("9111112222", 0)
    assert whatsapp.recipient("Ravi", "111@lid") == "Ravi (number ending 2222)"


@pytest.mark.parametrize("more", [("Ravi", "9111113333" + P), ("Ravi", "222@lid"), ("Ravi", "1@g.us")])
def test_two_people_who_could_be_the_hidden_one_stay_a_question(tmp_path, wa_db, more):
    wa_db(("Ravi", "9111112222" + P), ("Ravi", "111@lid"), more)
    chat = whatsapp.find_chat("Ravi", jid="111@lid")
    assert chat.jid == "111@lid" and chat.twins


def test_delete_finds_the_short_message_itself(w, monkeypatch, tmp_path):
    lines = [(1.0, 500.0, "ok 10:32"), (1.0, 600.0, "looking forward 10:40"), (1.0, 700.0, "ok see you at six 10:41")]
    clicked = []

    async def sh(args, timeout=0):
        pathlib.Path(args[-1]).write_bytes(b"x")
        return 0, ""

    async def opened(*a):
        return "Ravi"

    async def window():
        return 0, 0, 1000, 800

    async def nothing():
        pass
    monkeypatch.setattr(registry, "sh", sh)
    monkeypatch.setattr(screen, "_screen_size", lambda: (1000, 800))
    monkeypatch.setattr(screen, "_ocr_hits", lambda path, text: [(0.5, y / 800, ln) for _, y, ln in lines if text.lower() in ln])
    monkeypatch.setattr(screen, "_click", lambda x, y, *a: clicked.append(y))
    monkeypatch.setattr(whatsapp, "_open_chat", opened)
    monkeypatch.setattr(whatsapp, "_window", window)
    monkeypatch.setattr(whatsapp, "_guard", nothing)
    with pytest.raises(ToolError, match="menu did not open"):
        run(whatsapp.whatsapp_delete_last("Ravi", "ok"))
    assert clicked == [pytest.approx(70 + 500 / 800 * 730)]


# ---------------------------------------------------------------- V14: Instagram names
def test_the_instagram_question_shows_the_at_name(w, monkeypatch):
    threads = [{"thread_id": "1", "thread_title": "Priya Sharma", "users": [{"username": "priya.s", "full_name": "Priya Sharma"}]},
               {"thread_id": "2", "thread_title": "Priya", "users": [{"username": "xx_9", "full_name": "Priya"}]},
               {"thread_id": "3", "thread_title": "Priya", "users": [{"username": "p3", "full_name": "Priya"}]}]
    raw = {"now": threads[:2]}

    async def js(url, script, **k):
        return "200 " + json.dumps({"inbox": {"threads": raw["now"]}})
    monkeypatch.setattr(inbox, "_safari_js", js)
    w.answer = False
    run(registry.execute("instagram_send", {"to": "Priya", "text": "hi"}))
    assert w.asked == ["Send on Instagram to Priya (@xx_9): hi"]
    raw["now"] = threads
    ok, out = run(registry.execute("instagram_send", {"to": "Priya", "text": "hello"}))
    assert not ok and "Priya (@xx_9), Priya (@p3)" in out
    assert run(REGISTRY["instagram_send"].resolve({"to": "Priya (@p3)", "text": "x"}))["thread"] == "3"
    away._save({"away": True, "drafts": [_held("Priya", source="instagram", handle="xx_9")]})
    assert "Priya (@xx_9)" in REGISTRY["send_draft"].describe({"number": 1})


# ---------------------------------------------------------------- V15 / V16: the small files
@pytest.fixture
def locked(monkeypatch, tmp_path):
    f, state = tmp_path / "q.json", {"no": 0, "left": 99}
    f.write_text("[1]")
    real = pathlib.Path.read_bytes

    def read(self):
        if self == f and state["no"] and state["left"]:
            state["left"] -= 1
            raise OSError(state["no"], "x")
        return real(self)
    monkeypatch.setattr(pathlib.Path, "read_bytes", read)
    monkeypatch.setattr(store, "_tell", lambda line: None)
    return f, state


def test_a_file_that_cannot_be_read_is_kept(locked):
    f, state = locked
    state["no"] = errno.EACCES
    assert store.load_json(f, list) == [] and f.with_name("q.json.bad").read_text() == "[1]"


def test_a_passing_fault_is_tried_again_or_left_to_the_caller(locked):
    f, state = locked
    state.update(no=errno.EIO, left=1)
    assert store.load_json(f, list) == [1]
    state.update(no=errno.EMFILE, left=99)
    with pytest.raises(OSError):
        store.load_json(f, list)
    assert f.exists() and not f.with_name("q.json.bad").exists()


def test_a_file_saved_with_a_mark_in_front_is_not_damaged(tmp_path):
    f = tmp_path / "b.json"
    f.write_text('[{"id": 1}]', encoding="utf-8-sig")
    assert store.load_json(f, list) == [{"id": 1}] and f.exists()


# ---------------------------------------------------------------- V17 / V18
def test_a_cut_command_says_so():
    assert "more characters" in REGISTRY["run_command"].describe({"command": "x" * 200})


def test_a_search_panel_that_closed_says_what_to_do(w):
    w.front, w.on_ask = "spotlight", lambda: setattr(w, "front", "finder")
    ok, out = run(registry.execute("press_keys", {"keys": "return"}))
    assert not ok and "open_app" in out and w.did == []
