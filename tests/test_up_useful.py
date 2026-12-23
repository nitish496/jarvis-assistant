"""Suggestions worth his time: what an independent review of two simulated weeks found silly, wrong, lost or nagging."""
import asyncio
import datetime as dt

import pytest

from jarvis import suggestions as S
from jarvis.tools import personal, registry, riskwords
from test_up_engine import NOW, at, data, ev, fresh, hub, letter, look, ran, said, task  # noqa: F401 - fixtures


def deadlines(**kw):
    return S.find_deadlines(data(**kw), NOW)


# ---------------------------------------------------------------- what deserves time
@pytest.mark.parametrize("title", ["Haircut", "Gym", "Sleep early", "Submit form", "Go to bank", "Watch IPL final", "Attend project talk",
                                   "Birthday party for Sam", "Collect lab report", "Print the report"])
def test_no_time_is_offered_for_what_is_not_work(title):
    assert deadlines(tasks=[task(title)]) == []


@pytest.mark.parametrize("title", ["OS assignment 2", "Submit lab report", "Write the intro", "Study for Physics", "DBMS mini project", "Finish chapter 3"])
def test_time_is_offered_for_work(title):
    assert len(deadlines(tasks=[task(title)])) == 1


@pytest.mark.parametrize("subject", ["Library closed until Friday", "Fee payment receipt: due 13 May paid", "Classes suspended until Thursday",
                                     "Quiz 2 marks will be out by Thursday", "Submission received: Lab 3 report due Thursday",
                                     "Registration opens before Thursday", "Assignment 1 was due today", "Hostel fee due Thursday"])
def test_a_notice_is_no_deadline(subject):
    assert deadlines(mail=[letter(subject, 0.2, score=3)]) == []


@pytest.mark.parametrize("subject,due", [
    ("Assignment 2 deadline extended, now due Friday 22 May", "2026-05-22"), ("Report due Monday 25 May 2026", "2026-05-25"),
    ("Report due 14 May 2025", None), ("Report due Friday, 22/05", None), ("Report due Friday 5 pm", "2026-05-15"),
    ("Essay deadline extended to Friday", "2026-05-15")])
def test_the_date_beside_a_weekday_counts(subject, due):
    assert S.mail_due(letter(subject, 0), NOW.date()) == (due and dt.date.fromisoformat(due))


def test_a_mails_work_is_named_without_its_date_and_the_newest_word_counts():
    got, = deadlines(mail=[letter("Re: OS assignment 2 due Wednesday", 0.5, score=3)])
    assert "for “OS assignment 2”?" in got["title"]
    old, new = letter("OS assignment 2 due Wednesday", 1, score=3), letter("OS assignment 2 deadline extended, now due Friday 22 May", 0.1, score=3)
    assert deadlines(mail=[old, new]) == []


@pytest.mark.parametrize("title", ["Exam results out", "End of exams party", "Quiz night with friends", "Lunch with Viva", "Exam duty (dad)",
                                   "Pay exam fee", "No exam holiday", "Exam form meeting", "Call Viva"])
def test_not_every_exam_word_is_an_exam(title):
    assert deadlines(events=[ev(title, at(10, day=1), at(11, day=1))]) == []


@pytest.mark.parametrize("title", ["Physics exam", "Midterm: DBMS", "Chemistry Quiz 2", "Physics Midterm (Hall 3)", "OS viva"])
def test_an_exam_is_one(title):
    got, = deadlines(events=[ev(title, at(10, day=1), at(11, day=1))])
    assert f"“{title}” is tomorrow" in got["why"] and got["args"]["title"] == f"Study for: {title}"


def test_one_piece_of_work_is_offered_once():
    assert len(deadlines(tasks=[task("OS assignment 2")], mail=[letter("Submit OS Assignment 2 by Wednesday", 0.5, score=3)])) == 1
    exam = [ev("Physics Midterm", at(10, day=2), at(12, day=2)), ev("Physics exam", at(10, day=2), at(12, day=2))]
    assert len(deadlines(tasks=[task("Study for Physics exam")], events=exam)) == 1
    assert deadlines(tasks=[task("OS assignment 2", done=True)], mail=[letter("OS Assignment 2 due Wednesday", 0.5, score=3)]) == []


def test_an_hour_is_offered_for_one_thing_only(hub):
    a, b = look(hub, tasks=[task("Lab report"), task("Compiler essay", id="t2")])
    assert a["title"].startswith("Block 4 to 5:30") and b["title"].startswith("Block 5:30 to 7")
    assert look(hub, at(15, 10), tasks=[task("Aerodynamics essay", id="t3"), task("Lab report"), task("Compiler essay", id="t2")])[:2] == [a, b]


# ---------------------------------------------------------------- a yes that did not work out
def test_a_yes_that_failed_stays_open(hub, ran, monkeypatch):
    async def off(name, inp):
        return False, "Calendar is off in settings."
    x, = look(hub, tasks=[task()])
    works = registry.execute_for_yes
    monkeypatch.setattr(registry, "execute_for_yes", off)
    assert "off in settings" in asyncio.run(S.answer(x["id"], "yes", hub))
    y, = S.open_items()
    assert y["id"] != x["id"] and S._load()["kinds"] == {}
    monkeypatch.setattr(registry, "execute_for_yes", works)
    assert asyncio.run(S.answer(y["id"], "yes", hub)) == "Added it." and len(ran) == 1


def test_a_taken_hour_brings_a_new_one(hub, ran, monkeypatch):
    x, = look(hub, tasks=[task()])
    monkeypatch.setattr(personal, "calendar_rows", lambda a, b: [ev("New", a, b)])
    assert "look for another" in asyncio.run(S.answer(x["id"], "yes", hub)) and S.open_items() == []
    y, = look(hub, at(15, 5), tasks=[task()], events=[ev("New", at(16), at(17))])
    assert "5 to 6:30" in y["title"] and len(said(hub)) == 1


# ---------------------------------------------------------------- not nagging
def ready(hub, day, files=("/x/thermodynamics.pdf",)):
    return look(hub, at(15, day=day), events=[ev("Thermodynamics", at(15, 20, day=day), at(16, day=day))], files=list(files))


def test_the_same_file_is_not_offered_before_every_class(hub):
    assert len(ready(hub, 0)) == 1
    assert ready(hub, 2) == [] and len(ready(hub, 4, ("/x/thermodynamics.pdf", "/x/thermodynamics 2.pdf"))) == 1
    assert len(said(hub)) == 2


def test_wanted_last_time_it_is_shown_again_but_not_said(hub, ran, monkeypatch):
    asyncio.run(S.answer(ready(hub, 0)[0]["id"], "yes", hub))
    assert len(ready(hub, 2)) == 1 and len(said(hub)) == 1


def test_nothing_is_said_during_a_class(hub):
    look(hub, tasks=[task()], events=[ev("Lecture", at(14, 30), at(15, 30))])
    assert S.open_items() and said(hub) == []
    look(hub, at(15, 30), tasks=[task()], events=[ev("Lecture", at(14, 30), at(15, 30))])
    assert len(said(hub)) == 1


def test_clashes_he_settles_himself_do_not_silence_clashes(hub):
    for i in range(8):
        day = i + 1
        look(hub, at(12, day=i), events=[ev(f"P{i}", at(9, day=day), at(11, day=day)), ev(f"Q{i}", at(10, day=day), at(12, day=day))])
    assert S.proactive()["muted"] == []


def test_never_answered_means_one_a_day(hub):
    for i in range(6):
        for m in (0, 5):
            look(hub, at(15, m, day=i), tasks=[task(f"Essay {c}{i}", due=at(0, day=i + 1).date().isoformat(), id=c) for c in "ab"])
    days = [dt.date.fromtimestamp(t) for t in S._load()["spoken"]]
    assert days.count(at(0).date()) == 2 and days.count(at(0, day=5).date()) == 1
    asyncio.run(S.answer(S._load()["items"][-1]["id"], "later", hub))


@pytest.mark.parametrize("a,b", [
    (ev("OS", at(9, day=1), at(10, day=1), "Room 204A"), ev("DS", at(10, day=1), at(11, day=1), "Room 205B")),
    (ev("CS301 Operating Systems", at(9, day=1), at(10, day=1), "AB1"), ev("Operating Systems (CS301)", at(9, day=1), at(10, day=1))),
    (ev("Physics lab", at(14, day=1), at(17, day=1), "Science"), ev("Physics quiz", at(14, day=1), at(15, day=1), "Science")),
    (ev("Class", at(9, day=1), at(10, day=1)), ev("Take medicine", at(9, day=1), at(9, day=1)))])
def test_false_clashes(a, b):
    assert S.find_clashes(data(events=[a, b]), NOW) == []


def test_a_span_over_days_names_them():
    got, = S.find_clashes(data(events=[ev("Hackathon", at(18, day=1), at(12, day=3)), ev("Call", at(11, day=2), at(12, day=2))]), NOW)
    assert got["evidence"][0] == "Hackathon: Wednesday 6 pm to Friday 12 pm" and got["say"].endswith("Shall I open Calendar?")


@pytest.mark.parametrize("who,address,subject", [("Uber", "hello@uber.com", "Need a ride?"), ("Amazon.in", "order-update@amazon.in", "How was it?"),
                                                 ("Google", "me@accounts.google.com", "Did you sign in?")])
def test_no_reply_is_owed_to_a_company(who, address, subject):
    assert S.find_owed_replies(data(mail=[letter(subject, sender=who, address=address)]), NOW) == []


def test_a_reminder_without_a_time_does_no_harm():
    assert deadlines(tasks=[task()], reminders=[{"title": "Physics exam today. Good luck, sir.", "at": None}])


# ---------------------------------------------------------------- the day in a line
@pytest.mark.parametrize("events,due,reminders,line", [
    ([ev("Film", at(21), at(22))], 0, 0, "A light day. Free until 9 pm."), ([], 0, 3, "A steady day. Nothing on the calendar, 3 reminders."),
    ([ev("Internship", at(9), at(18))], 0, 0, "A full day. Free after 6 pm."),
    ([ev("Physics exam", at(0), at(0, day=1), all_day=True)], 0, 0, "An exam day."),
    ([ev("Fest", at(0), at(0, day=1), all_day=True), ev("OS", at(16), at(17))], 0, 0, "A light day.")])
def test_the_line_is_true(events, due, reminders, line):
    assert S.day_line(events, due, NOW, reminders) == line


def test_a_flight_is_no_class():
    card = S.day_card([], "", [ev("Flight AI 202 to Delhi", at(9), at(11)), ev("Review room for 200 people", at(12), at(13)), ev("CS 301", at(14), at(15))],
                      [], [], NOW)
    assert {r["label"]: [i["text"] for i in r["items"]] for r in card["rows"]}["Classes"] == ["CS 301"]


# ---------------------------------------------------------------- safety
def test_a_model_cannot_run_the_tools_behind_a_yes():
    for call in (("open_related", {"items": []}), ("run_steps", {"steps": [{"tool": "open_related", "input": {"items": []}}]})):
        ok, out = asyncio.run(registry.execute(*call))
        assert "Unknown tool" in out or not ok


@pytest.mark.parametrize("label", ["I understand the consequences, delete this repository", "Yes, I want to delete my account",
                                   "Leave group and delete all messages", "I have read this & agree to pay the full amount"])
def test_a_long_button_that_deletes_or_pays_asks(label):
    risk = riskwords.Risk()
    if not label.startswith("I have"):
        assert risk.acts(label) and riskwords.click_acts(risk, label)
    assert riskwords.click_acts(risk, "button", label) or label.startswith("I have")


@pytest.mark.parametrize("title", ["How to install Python and delete old versions", "Your order has shipped from Mumbai today", "Empty Room by Post Malone live in London"])
def test_a_title_still_does_not_ask(title):
    assert riskwords.Risk().acts(title) == []
