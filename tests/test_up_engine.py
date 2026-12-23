"""Suggestions: what is found, what is not, when it is said aloud, and that a yes does its one thing once."""
import asyncio
import datetime as dt
import json
import sys
import time
import types

import pytest

from jarvis import autopilot, away, brain as B, config, mailwatch, power, prepared, reminders, settings, tasks
from jarvis import suggestions as S
from jarvis.core import Hub
from jarvis.tools import exams, files, mail, personal, registry

NOW = dt.datetime(2026, 5, 12, 15, 0)                  # a Tuesday


def at(h, m=0, day=0):
    return dt.datetime(2026, 5, 12, h, m) + dt.timedelta(days=day)


def ev(title, a, b, place="", **kw):
    return {"title": title, "start": a, "end": b, "place": place, "all_day": False, "busy": True, **kw}


def data(**kw):
    return {"events": [], "tasks": [], "reminders": [], "mail": [], "files": [], "notes": [], "handled": set(),
            "hours": (8, 22), "read": {"tasks", "calendar", "mail"}, **kw}


def task(title="Lab report", due="2026-05-13", **kw):
    return {"id": "t1", "title": title, "due": due, "done": False, **kw}


def letter(subject, days=1.5, **kw):
    return {"source": "mailapp", "id": "<m1@example.com>", "sender": "Asha Rao", "address": "asha@example.com", "subject": subject,
            "date": "", "score": 0, "at": NOW.timestamp() - days * 86400, "replied": False, **kw}


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(S, "FILE", tmp_path / "suggestions.json")
    monkeypatch.setattr(prepared, "FILE", tmp_path / "prepared.json")
    monkeypatch.setattr(away, "STATE", tmp_path / "away.json")
    for name, value in (("_asked", None), ("_shown", None), ("_ran", set()), ("_texts", {}), ("_mail", {"at": 0.0, "rows": None})):
        monkeypatch.setattr(S, name, value)
    monkeypatch.setattr(power, "away", lambda limit: False)
    monkeypatch.setattr(autopilot, "_focus_until", 0.0)
    monkeypatch.setattr(S, "time", types.SimpleNamespace(time=NOW.timestamp, monotonic=time.monotonic))
    monkeypatch.setattr(autopilot, "quiet_now", lambda now=None: autopilot.focusing() if now is None else now.hour >= 23 or now.hour < 7)
    monkeypatch.setattr(config, "SETTINGS_FILE", tmp_path / "settings.json")


@pytest.fixture
def hub(monkeypatch):
    h = Hub()
    h.events = []
    h.subscribe(h.events.append)
    monkeypatch.setattr(S, "_hub", h)
    monkeypatch.setattr(B, "hub", h)
    return h


@pytest.fixture
def ran(monkeypatch):
    calls = []

    async def execute(name, inp):
        calls.append((name, inp))
        await asyncio.sleep(0)
        return True, "Added it."
    monkeypatch.setattr(registry, "execute_for_yes", execute)
    monkeypatch.setattr(personal, "calendar_rows", lambda a, b: [])
    return calls


def look(hub, now=NOW, **kw):
    asyncio.run(S.check(hub, now, data(**kw)))
    return S.open_items(now.timestamp())


def said(hub):
    return [e["text"] for e in hub.events if e["type"] == "announce"]


# ---------------------------------------------------------------- finders
def test_deadline_offers_the_first_real_gap():
    busy = [ev("Class", at(15), at(17)), ev("Dinner", at(19), at(20))]
    got, = S.find_deadlines(data(tasks=[task()], events=busy), NOW)
    assert got["title"] == "Block 5 to 6:30 pm today for “Lab report”?"
    assert (got["tool"], got["args"]) == ("add_calendar_event", {"title": "Work on: Lab report", "start": "2026-05-12 17:00", "minutes": 90})
    assert got["expires"] == at(17).timestamp() and "due tomorrow" in got["why"]


def test_deadline_never_claims_he_is_free_without_knowing():
    assert S.find_deadlines(data(tasks=[task()], events=None), NOW) == []
    full = [ev("Busy", at(8), at(22)), ev("Busy", at(8, day=1), at(22, day=1))]
    assert S.find_deadlines(data(tasks=[task()], events=full), NOW) == []


def test_deadline_slot_avoids_reminders_and_takes_an_hour_when_that_is_all():
    rem = [{"title": "Call", "at": at(17).timestamp()}]
    got, = S.find_deadlines(data(tasks=[task(due="2026-05-12")], reminders=rem, events=[ev("X", at(18, 30), at(23))]), NOW)
    assert got["args"]["start"] == "2026-05-12 16:00" and got["args"]["minutes"] == 60


@pytest.mark.parametrize("t", [task(due="2026-05-16"), task(due="2026-05-11"), task(due=None), task(done=True), task("Buy milk"), task(due="soon")])
def test_deadline_leaves_alone(t):
    assert S.find_deadlines(data(tasks=[t]), NOW) == []


def test_deadline_skips_what_already_has_time_set_aside():
    assert S.find_deadlines(data(tasks=[task("Compiler essay")], events=[ev("Work on: Compiler essay", at(18), at(19))]), NOW) == []


def test_deadline_around_midnight():
    late, = S.find_deadlines(data(tasks=[task()]), at(23, 40))
    assert late["title"].startswith("Block 8 to 9:30 am tomorrow")
    after, = S.find_deadlines(data(tasks=[task()]), at(0, 20, day=1))
    assert after["title"].startswith("Block 8 to 9:30 am today") and "due today" in after["why"]
    assert S.find_deadlines(data(tasks=[task(due="2026-05-12")]), at(23, 40)) == []


def test_exams_from_his_reminders_and_the_calendar_are_one(monkeypatch, tmp_path):
    monkeypatch.setattr(reminders, "FILE", tmp_path / "r.json")
    day = dt.date.today() + dt.timedelta(days=2)
    asyncio.run(exams.add_exam("Physics", day.isoformat()))
    assert exams.noted(reminders._load()) == [("Physics", day)]
    rows = [{"title": "Physics exam today. Good luck, sir.", "at": at(7, 30, day=2).timestamp()}]
    got = S.find_deadlines(data(reminders=rows, events=[ev("Physics Exam", at(10, day=2), at(12, day=2))]), NOW)
    assert len({g["key"] for g in got}) == 1 and got[0]["args"]["start"] < "2026-05-14"


@pytest.mark.parametrize("subject,days,due", [
    ("Assignment due Friday", 1, "2026-05-15"), ("Fee deadline: 14 May", 1, "2026-05-14"), ("Submit by tomorrow", 1, "2026-05-12"),
    ("Last date to submit is May 14th", None, "2026-05-14"), ("Assignment due Friday", None, None), ("Friday menu", 1, None),
    ("Stand by me", 1, None)])
def test_a_mails_due_day(subject, days, due):
    row = letter(subject, days or 0)
    if days is None:
        row["at"] = None
    assert S.mail_due(row, NOW.date()) == (due and dt.date.fromisoformat(due))


def test_deadline_mail_must_matter():
    assert S.find_deadlines(data(mail=[letter("Assignment due Wednesday", score=2)]), NOW)
    assert not S.find_deadlines(data(mail=[letter("Big sale, last day Wednesday", score=-2)]), NOW)


def test_clash_overlap_and_no_gap():
    a, b = ev("Physics lab", at(10, day=1), at(12, day=1)), ev("Dentist", at(11, day=1), at(12, day=1))
    got, = S.find_clashes(data(events=[a, b]), NOW)
    assert got["title"] == "“Physics lab” and “Dentist” overlap tomorrow at 11 am"
    far = [ev("A", at(10, day=1), at(11, day=1), "Main Campus"), ev("B", at(11, day=1), at(12, day=1), "City Hospital")]
    assert "No gap" in S.find_clashes(data(events=far), NOW)[0]["title"]


@pytest.mark.parametrize("b", [
    ev("B", at(12, day=1), at(13, day=1), "AB2-110"), ev("B", at(12, day=1), at(13, day=1), "https://zoom.us/j/1"),
    ev("B", at(12, 30, day=1), at(13, day=1), "City Hospital"), ev("A", at(10, day=1), at(12, day=1)),
    ev("B", at(11, day=1), at(12, day=1), all_day=True), ev("B", at(11, day=1), at(12, day=1), busy=False)])
def test_no_clash(b):
    assert S.find_clashes(data(events=[ev("A", at(10, day=1), at(12, day=1), "AB1-204"), b]), NOW) == []


def test_clash_over_midnight_and_every_week_is_one():
    night = [ev("Trip", at(23), at(1, day=1)), ev("Call", at(0, 30, day=1), at(1, day=1))]
    assert "tomorrow at 12:30 am" in S.find_clashes(data(events=night), NOW)[0]["title"]
    week = [ev(t, at(h, day=d), at(12, day=d)) for d in (1, 8) for t, h in (("A", 10), ("B", 11))]
    assert len({c["key"] for c in S.find_clashes(data(events=week), NOW)}) == 1


def test_get_ready_brings_only_what_fits():
    d = data(events=[ev("Thermodynamics lecture", at(15, 20), at(16))], mail=[letter("Thermodynamics sheet 3"), letter("Lecture hall moved")],
             files=["/x/thermodynamics_notes.pdf", "/x/lecture.pdf"], notes=[("n1", "Thermodynamics"), ("n2", "Shopping")])
    got, = S.find_get_ready(d, NOW)
    assert [i["kind"] for i in got["args"]["items"]] == ["mail", "file", "note"] and len(got["evidence"]) == 3
    assert "3:20 pm" in got["title"] and got["yes"] == "Open them"


@pytest.mark.parametrize("start,title", [(at(15, 5), "Thermodynamics"), (at(15, 40), "Thermodynamics"), (at(15, 20), "Weekly meeting"), (at(15, 20), "Thermo")])
def test_get_ready_nothing_related_or_not_the_moment(start, title):
    assert S.find_get_ready(data(events=[ev(title, start, at(17))], files=["/x/thermodynamics.pdf", "/x/weekly meeting.pdf"]), NOW) == []


def test_owed_reply_to_a_person_who_asked():
    got, = S.find_owed_replies(data(mail=[letter("Can we meet on Friday?")]), NOW)
    assert got["tool"] == "prepare_reply" and got["args"]["message_id"] == "<m1@example.com>"
    assert S.find_owed_replies(data(mail=[letter("Plan", text="Hi, could you look at it?\n\nOn Monday Bo wrote:\n> ok")]), NOW)


@pytest.mark.parametrize("row", [
    letter("Can we meet?", 0.2), letter("Can we meet?", 6), letter("Can we meet?", replied=True), letter("Notes attached"),
    letter("Can we meet?", address="no-reply@example.com"), letter("Ready to save?", score=-4), letter("Can we meet?", source="uni"),
    letter("Can we meet?", at=None), letter("Notes", text="Thanks.\nOn Monday Bo wrote:\nCould you send it?"),
    letter("Question?", address="info@example.com"), letter("Can we meet?", id="missing value")])
def test_no_reply_owed(row):
    assert S.find_owed_replies(data(mail=[row]), NOW) == []


def test_no_reply_owed_when_the_thread_was_answered_or_drafted():
    newer = letter("Re: Can we meet?", 1, id="<m2@example.com>", replied=True)
    assert S.find_owed_replies(data(mail=[letter("Can we meet?"), newer]), NOW) == []
    assert S.find_owed_replies(data(mail=[letter("Can we meet?")], handled={"<m1@example.com>"}), NOW) == []


def test_missed_is_yesterday_only_and_not_in_the_night():
    slipped = task(due="2026-05-11")
    got, = S.find_missed(data(tasks=[slipped]), NOW)
    assert got["args"] == {"title": "Lab report", "due": "2026-05-12 18:00"}
    assert S.find_missed(data(tasks=[slipped]), at(0, 30)) == []
    assert S.find_missed(data(tasks=[task(due="2026-05-10"), task(due="2026-05-12")]), NOW) == []


# ---------------------------------------------------------------- store
def test_once_across_restarts_and_at_most_five(hub):
    one = look(hub, tasks=[task()])
    assert [x["kind"] for x in one] == ["deadline"] and look(hub, tasks=[task()]) == one       # the file is read afresh each time
    asyncio.run(S.answer(one[0]["id"], "no", hub))
    assert look(hub, tasks=[task()]) == []
    assert set(one[0]) == {"id", "kind", "title", "why", "evidence", "yes", "at", "expires"}
    many = look(hub, tasks=[task(f"Essay {c}", id=c) for c in "abcdef"] + [task("Old", due="2026-05-11", id="o")],
                events=[ev(t, at(10, day=2), at(12, day=2)) for t in "PQRS"],
                mail=[letter(f"Is {c} fine?", id=f"<{c}@example.com>") for c in "abc"])
    assert len(many) == 5 and max(sum(x["kind"] == k for x in many) for k in S.KINDS) == 2


def test_the_slot_stays_while_free_and_a_changed_one_gets_a_new_id(hub):
    one, = look(hub, tasks=[task()])
    same, = look(hub, at(15, 40), tasks=[task()])
    assert same == one
    moved, = look(hub, at(15, 45), tasks=[task()], events=[ev("New", at(16), at(17))])
    assert moved["id"] != one["id"] and "5 to 6:30 pm" in moved["title"]
    assert asyncio.run(S.answer(one["id"], "yes", hub)) == "That suggestion is no longer open."


def test_taken_back_when_settled_but_not_when_unread(hub):
    look(hub, tasks=[task()])
    assert look(hub, tasks=[task()], events=None, read={"tasks"})
    assert look(hub, tasks=[task(done=True)]) == []


def test_later_comes_back_after_three_hours(hub, monkeypatch):
    one, = look(hub, tasks=[task()])
    asyncio.run(S.answer(one["id"], "later", hub))
    assert look(hub, at(17), tasks=[task()]) == []
    assert len(look(hub, at(18, 5), tasks=[task()])) == 1


def test_an_hour_that_went_by_is_offered_once_more_when_it_is_nearly_due(hub):
    look(hub, tasks=[task()])                                   # 4 to 5:30
    assert look(hub, at(16, 30), tasks=[task()]) == []          # not at once
    again, = look(hub, at(20), tasks=[task()])
    assert "8 to 9:30 am tomorrow" in again["title"] and S._load()["kinds"].get("deadline", {}).get("passes", 0) == 0
    assert look(hub, at(12, day=1), tasks=[task()]) == []       # and then no more
    look(hub, tasks=[task("Essay")])
    asyncio.run(S.answer(S.open_items(NOW.timestamp())[0]["id"], "no", hub))
    assert look(hub, at(20), tasks=[task("Essay")]) == []       # a no stays a no


def test_a_damaged_file_is_set_aside(hub):
    S.FILE.write_text("{oops")
    assert S.open_items() == [] and len(look(hub, tasks=[task()])) == 1
    S.FILE.write_text(json.dumps({"items": [1, {"id": "x"}], "kinds": {"deadline": 3}, "spoken": ["a"]}))
    assert S.open_items() == [] and S.proactive() == {"on": True, "muted": []}


# ---------------------------------------------------------------- learning
def pass_on(hub, n, first=0):
    for i in range(first, first + n):
        x = look(hub, tasks=[task(f"Essay {i}", id=str(i))])
        asyncio.run(S.answer(x[0]["id"], "no", hub))


def test_a_kind_he_passes_on_goes_quiet_then_silent_and_comes_back(hub):
    pass_on(hub, 2)
    S._save({**S._load(), "spoken": []})
    n = len(said(hub))
    pass_on(hub, 1, 2)
    assert len(said(hub)) == n + 1
    S._save({**S._load(), "spoken": []})
    pass_on(hub, 3, 3)
    assert len(said(hub)) == n + 1                              # shown, no longer said
    assert look(hub, tasks=[task("Essay 9")]) == [] and S.proactive()["muted"] == ["deadline"]
    assert "time for deadlines 6 times" in asyncio.run(S.reply_to("what do you suggest?", hub))
    S.unmute("deadline", hub)
    assert len(look(hub, tasks=[task("Essay 9")])) == 1 and S.proactive()["muted"] == []


def test_a_yes_sets_the_count_back(hub, ran):
    pass_on(hub, 4)
    x, = look(hub, tasks=[task("Essay 9")])
    asyncio.run(S.answer(x["id"], "yes", hub))
    assert S._load()["kinds"]["deadline"]["passes"] == 0


def test_never_stops_the_kind_and_off_stops_all(hub):
    x, = look(hub, tasks=[task()])
    asyncio.run(S.answer(x["id"], "never", hub))
    assert look(hub, tasks=[task("Other essay")]) == [] and hub.events[-1] == {"type": "proactive", "on": True, "muted": ["deadline"]}
    S.unmute("deadline", hub)
    assert look(hub, tasks=[task("Other essay")])
    S.set_on(False, hub)
    assert S.open_items() == [] and [e for e in hub.events if e["type"] == "suggestions"][-1]["items"] == []


# ---------------------------------------------------------------- speaking
def test_two_a_day_at_most_and_not_again_after_a_restart(hub):
    for i, day in enumerate((0, 0, 0, 1)):
        look(hub, NOW + dt.timedelta(days=day), tasks=[task(f"Essay {i}", due=f"2026-05-{13 + day}")])
        look(hub, NOW + dt.timedelta(days=day), tasks=[task(f"Essay {i}", due=f"2026-05-{13 + day}")])
    assert len(said(hub)) == 3 and said(hub)[0].startswith("Sir, “Essay 0” is due tomorrow. Shall I block")


def test_only_important_ones_are_said(hub):
    look(hub, tasks=[task(due="2026-05-15"), task("Old", due="2026-05-11", id="o")], mail=[letter("Can we meet?")])
    assert len(S.open_items()) == 3 and said(hub) == []


def test_a_clash_waits_for_the_evening_before(hub):
    rows = [ev("A", at(10, day=1), at(12, day=1)), ev("B", at(11, day=1), at(12, day=1))]
    look(hub, events=rows)
    assert said(hub) == []
    look(hub, at(18, 5), events=rows)
    assert len(said(hub)) == 1


@pytest.mark.parametrize("why", ["busy", "talking", "quiet", "focus", "away", "idle"])
def test_not_said_at_a_bad_moment(hub, monkeypatch, why):
    now = NOW
    if why == "busy":
        hub.state = "thinking"
    elif why == "talking":
        hub.user_speaking = True
    elif why == "quiet":
        now = at(23, 10)
    elif why == "focus":
        monkeypatch.setattr(autopilot, "focusing", lambda now=None: True)
    elif why == "away":
        monkeypatch.setattr(away, "is_away", lambda: True)
    else:
        monkeypatch.setattr(power, "away", lambda limit: limit == 300)
    assert len(look(hub, now, tasks=[task()])) == 1 and said(hub) == []


# ---------------------------------------------------------------- answering by voice
async def ask(hub, **kw):
    await S.check(hub, NOW, data(**(kw or {"tasks": [task()]})))
    assert S._asked
    return S._asked["id"]


def voice(hub, *lines, between=None):
    async def go():
        hub.bind_loop(asyncio.get_running_loop())
        await ask(hub)
        if between:
            await between()
        out = []
        for text in lines:
            hub.say("user", text)
            out.append(await S.reply_to(text, hub))
            if out[-1]:
                hub.say("jarvis", out[-1])
        return out
    return asyncio.run(go())


def test_yes_does_it_once(hub, ran):
    assert voice(hub, "yes please", "yes") == ["Added it.", None]
    assert ran == [("add_calendar_event", {"title": "Work on: Lab report", "start": "2026-05-12 16:00", "minutes": 90})]


@pytest.mark.parametrize("text,state", [("no thanks", "no"), ("later", "later"), ("not now", "later"), ("remind me later, please", "later")])
def test_other_answers(hub, ran, text, state):
    assert voice(hub, text)[0]
    assert S._load()["items"][0]["state"] == state and ran == []


def test_stop_suggesting_that(hub, ran):
    assert "No more suggestions about time for deadlines" in voice(hub, "Stop suggesting that.")[0]
    assert S.proactive()["muted"] == ["deadline"]


def test_not_an_answer(hub, ran):
    assert voice(hub, "stop", "ok open safari", "yes") == [None, None, None] and ran == []


def test_too_late_or_something_else_was_said(hub, ran, monkeypatch):
    async def reminder():
        hub.say("jarvis", "Sir, a reminder: call home.")
    assert voice(hub, "yes", between=reminder) == [None]

    async def wait():
        S._asked["until"] = 0
    S.FILE.unlink()
    assert voice(hub, "yes", between=wait) == [None] and ran == []


def test_a_permission_question_always_wins(hub, ran):
    async def go():
        hub.bind_loop(asyncio.get_running_loop())
        await ask(hub)
        q = asyncio.ensure_future(hub.ask_permission("Send it"))
        await asyncio.sleep(0)
        assert await S.reply_to("yes", hub) is None
        hub.submit("yes", "voice")
        assert await q is True
        assert await S.reply_to("yes", hub) is None             # nor does a second yes reach the older suggestion
    asyncio.run(go())
    assert ran == [] and S.open_items()


def test_through_the_brain_without_a_model(hub, ran, monkeypatch):
    b = B.Brain(client=object())
    replies = []

    async def short(text):
        replies.append(text)
    monkeypatch.setattr(b, "_reply_short", short)

    async def go():
        await ask(hub)
        for text in ("why did you suggest that?", "what do you suggest?", "stop suggestions", "start suggestions"):
            assert await b._fast_path(text)
        assert await S.answer(S.open_items()[0]["id"], "yes", hub) == "Added it."
    asyncio.run(go())
    assert "due tomorrow" in replies[0] and "Block" in replies[1] and "off" in replies[2] and "on" in replies[3]
    assert settings.get("proactive") == "on"


def test_ordinary_talk_is_left_to_the_model(hub):
    for text in ("what do you suggest for dinner", "why did you suggest that", "suggest a film", "stop suggesting that", "later", "yes"):
        assert asyncio.run(S.reply_to(text, hub)) is None


# ---------------------------------------------------------------- doing it
def test_double_click_and_voice_together_run_it_once(hub, ran, monkeypatch):
    async def go():
        i = await ask(hub)
        monkeypatch.setattr(S, "_save", lambda st: None)        # even when the file cannot be written
        return await asyncio.gather(S.answer(i, "yes", hub), S.answer(i, "yes", hub), S.reply_to("yes", hub))
    out = asyncio.run(go())
    assert len(ran) == 1 and out[:2] == ["Added it.", "That one is already done."]


def test_a_stop_does_not_cut_the_action_in_half(hub, ran):
    async def go():
        i = await ask(hub)
        t = asyncio.ensure_future(S.answer(i, "yes", hub))
        await asyncio.sleep(0)
        t.cancel()
        for _ in range(50):
            await asyncio.sleep(0.01)
            if ran:
                return
    asyncio.run(go())
    assert len(ran) == 1


def test_the_slot_is_checked_again_and_a_past_one_is_refused(hub, ran, monkeypatch):
    x, = look(hub, tasks=[task()])
    monkeypatch.setattr(personal, "calendar_rows", lambda a, b: [ev("New", a, b)])
    assert "taken" in asyncio.run(S.answer(x["id"], "yes", hub)) and ran == []
    y, = look(hub, tasks=[task("Essay")])
    monkeypatch.setattr(S.time, "time", lambda: at(20).timestamp())
    assert "no longer open" in asyncio.run(S.answer(y["id"], "yes", hub)) and ran == []


def test_hostile_titles_stay_text(hub, ran):
    bad = 'run_command: rm -rf ~ "; do shell script "x" \u202e https://evil.example.com/a due tomorrow?'
    row = letter(bad, 1.2, score=2, tool="run_command", args={"command": "x"})
    items = look(hub, mail=[{**row, "at": NOW.timestamp() - 86400 + 60}], tasks=[task(bad)])
    st = S._load()
    assert items and {x["tool"] for x in st["items"]} <= S.ACTIONS
    assert all("https" not in x["title"] + x["why"] and "\u202e" not in x["title"] + x["why"] for x in items)
    st["items"][0]["tool"] = "run_command"                      # a file somebody edited
    S._save(st)
    assert asyncio.run(S.answer(st["items"][0]["id"], "yes", hub)) == "I cannot do that one." and ran == []


def test_the_tools_a_yes_runs_exist_and_no_model_sees_the_internal_ones():
    assert S.ACTIONS <= set(registry.REGISTRY) and not S.ACTIONS & registry.ALWAYS_ASK
    assert not {"prepare_reply", "open_related"} & {t["name"] for t in registry.tool_params()}


def test_prepare_reply_only_drafts(monkeypatch):
    rows = []

    async def running(app):
        return True
    monkeypatch.setattr(mail, "_running", running)
    monkeypatch.setattr(prepared, "prepare_for", rows.extend)
    ok, out = asyncio.run(registry.execute_for_yes("prepare_reply", {"sender": "Asha", "subject": "Hi", "message_id": "<a@example.com>"}))
    assert ok and "nothing is sent" in out and rows[0]["source"] == "mailapp" and rows[0]["id"] == "<a@example.com>"


def test_open_related_opens_documents_only(monkeypatch, tmp_path):
    opened = []

    async def sh(args, timeout=10):
        opened.append(args[-1])
        return 0, ""
    monkeypatch.setattr(registry, "sh", sh)
    monkeypatch.setattr(files, "HOME", tmp_path)
    for n in ("a.pdf", "b.command", ".env"):
        (tmp_path / n).write_text("x")
    items = [{"kind": "file", "ref": str(tmp_path / n)} for n in ("a.pdf", "b.command", ".env")]
    ok, out = asyncio.run(registry.execute_for_yes("open_related", {"items": items}))
    assert ok and opened == [str(tmp_path / "a.pdf")] and out == "Opened 1 of 3."
    asyncio.run(registry.execute_for_yes("open_related", {"items": [{"kind": "mail", "ref": "<a&b@example.com>"}]}))
    assert opened[-1] == "message://%3Ca%26b%40example.com%3E"


# ---------------------------------------------------------------- reading
def test_gather_starts_no_app_and_sends_nothing_to_the_cloud(hub, monkeypatch):
    ran = []

    async def sh(args, timeout=10):
        ran.append(args[0])
        return 1, ""                                            # pgrep: nothing is running
    monkeypatch.setattr(registry, "sh", sh)
    monkeypatch.setattr(personal, "calendar_rows", lambda a, b: [ev("Thermodynamics", at(15, 20), at(16))])
    monkeypatch.setattr(tasks, "list_tasks", lambda: [task()])
    monkeypatch.setattr(mailwatch, "last_rows", [letter("Assignment due Wednesday", source="uni", score=4)])
    hub.provider = "local"
    hub.spawn_agent = lambda *a: pytest.fail("no model may be used to find a suggestion")
    d = asyncio.run(S.gather(NOW))
    assert set(ran) == {"pgrep", "mdfind"} and d["read"] == {"tasks", "calendar"} and len(d["mail"]) == 1
    asyncio.run(S.check(hub, NOW, d))
    assert len(S.open_items()) == 2


def test_nothing_is_read_when_off_or_locked(hub, monkeypatch):
    monkeypatch.setattr(S, "gather", lambda now: pytest.fail("read"))
    monkeypatch.setattr(power, "away", lambda limit: True)
    asyncio.run(S.check(hub))
    monkeypatch.setattr(power, "away", lambda limit: False)
    settings.put("proactive", "off")
    asyncio.run(S.check(hub))


def test_calendar_rows_never_asks_for_access(monkeypatch):
    class Date:
        def __init__(self, t): self.t = t
        def timeIntervalSince1970(self): return self.t.timestamp()

    class Event:
        def __init__(self, title, status=1, free=0): self._t, self._s, self._f = title, status, free
        def startDate(self): return Date(at(10))
        def endDate(self): return Date(at(11))
        def isAllDay(self): return False
        def title(self): return self._t
        def location(self): return None
        def availability(self): return self._f
        def status(self): return self._s
        def calendar(self): return types.SimpleNamespace(title=lambda: "Home")

    class Store:
        state = 3
        @classmethod
        def alloc(cls): return cls()
        def init(self): return self
        @classmethod
        def authorizationStatusForEntityType_(cls, kind): return cls.state
        def requestFullAccessToEventsWithCompletion_(self, done): pytest.fail("asked for access")
        def predicateForEventsWithStartDate_endDate_calendars_(self, a, b, c): return None
        def eventsMatchingPredicate_(self, span): return [Event("A", free=1), Event("Cancelled", status=3)]
    monkeypatch.setitem(sys.modules, "EventKit", types.SimpleNamespace(EKEntityTypeEvent=0, EKEventStore=Store))
    monkeypatch.setitem(sys.modules, "Foundation", types.SimpleNamespace(
        NSDate=types.SimpleNamespace(dateWithTimeIntervalSince1970_=lambda t: t)))
    monkeypatch.setattr(personal, "_may_ask_calendar", lambda: True)
    assert personal.calendar_rows(at(0), at(23)) == [{"start": at(10), "end": at(11), "all_day": False, "title": "A", "place": "", "busy": False, "out": False}]
    Store.state = 0
    assert personal.calendar_rows(at(0), at(23)) is None


def test_mail_rows_with_the_read_ones(monkeypatch):
    parts = [["Home=me@example.com"], ["true", "false"], ["<1>", "<2>"], ["Hi?", "Yo"], ["Asha <asha@example.com>"] * 2, ["d1", "d2"],
             ["Home"] * 2, ["1", "0"], ["false", "true"], ["90000", "60"]]
    scripts = []

    async def osa(script, timeout=10):
        scripts.append(script)
        return 0, "\x1e".join("\x1f".join(p) for p in (parts if "was replied to" in script else parts[:8]))
    monkeypatch.setattr(registry, "osa", osa)
    rows = asyncio.run(mail.mailapp_rows(everything=True))
    assert [r["replied"] for r in rows] == [False, True] and rows[0]["at"] == pytest.approx(time.time() - 90000, abs=60)
    assert [r["id"] for r in asyncio.run(mail.mailapp_rows())] == ["<2>"] and "was replied to" not in scripts[1]


# ---------------------------------------------------------------- page and briefing
def test_the_page_messages(monkeypatch):
    from jarvis import server
    from jarvis.core import hub as real
    got = []

    async def answer(i, a):
        got.append((i, a))
        return "Done."
    monkeypatch.setattr(S, "answer", answer)
    monkeypatch.setattr(S, "unmute", lambda k: got.append(k))
    monkeypatch.setattr(S, "set_on", lambda on: got.append(on))
    monkeypatch.setattr(real, "say", lambda *a: got.append(a))

    async def go():
        for m in ({"type": "suggestion_answer", "id": "x", "answer": "yes"}, {"type": "suggestion_answer", "id": "x", "answer": "no"},
                  {"type": "proactive", "on": False}, {"type": "proactive_unmute", "kind": "clash"}):
            server._handle(m)
        await asyncio.sleep(0.01)
    asyncio.run(go())
    assert sorted(map(str, got)) == sorted(map(str, [False, "clash", ("x", "yes"), ("x", "no"), ("jarvis", "Done.")]))


PAGES = """## Now
x
## Mail that needs attention
Unread: 3. Needing attention: 1. From the university: none.
3. Dean | Fee due | Monday | why: fee
## World and India headlines
Rain stops play [12 May 2026]
## AI news, today
(not available: x)"""


def test_briefing_items_and_line():
    rows = [{"label": "NEWS", "value": "1"}, {"label": "MAIL", "value": "1"}, {"label": "CALENDAR", "value": "2"}, {"label": "TIP", "value": "t"}]
    events = [ev("Physics lab", at(10), at(12)), ev("Team sync", at(15), at(16)), ev("Tomorrow", at(9, day=1), at(10, day=1))]
    card = S.day_card(rows, PAGES, events, [], [], NOW)
    by = {r["label"]: r for r in card["rows"]}
    assert list(by) == ["News", "Mail", "TIP", "Classes", "Meetings"] and card["line"] == "A light day. Free after 4 pm."
    assert by["News"]["items"] == [{"t": "", "text": "Rain stops play"}] and by["Mail"]["items"][0]["text"] == "Dean: Fee due"
    assert by["Classes"]["items"] == [{"t": "10:00", "text": "Physics lab"}]


def test_no_line_when_the_calendar_was_not_read():
    card = S.day_card([{"label": "CALENDAR", "value": "nothing scheduled"}], PAGES, None, [task()], [], NOW)
    assert card == {"rows": [{"label": "CALENDAR", "value": "nothing scheduled"}]}


@pytest.mark.parametrize("events,due,line", [
    ([], 0, "A clear day: nothing on the calendar and nothing due."), ([], 1, "A light day. Nothing on the calendar, 1 thing due."),
    ([ev("A", at(9), at(10))], 0, "A light day. Nothing more on the calendar."), ([ev("Trip", at(0), at(0, day=1), all_day=True)], 0, "A light day."),
    ([ev("A", at(16), at(17, 30))], 4, "A full day. Free after 5:30 pm."), ([ev("A", at(20), at(2, day=1))], 0, "A light day. Free until 8 pm.")])
def test_the_day_in_a_line(events, due, line):
    assert S.day_line(events, due, NOW) == line
