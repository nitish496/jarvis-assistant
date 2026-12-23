"""The last independent review of background jobs and suggestions: each fault it reproduced stays fixed."""
import asyncio
import json
import shutil
import subprocess

import pytest

from jarvis import agents, jobs, jobtalk
from jarvis import suggestions as S
from jarvis.core import hub
from jarvis.tools import browser, personal, registry, screen
from jarvis.tools.riskwords import click_acts
from test_up_engine import at, data, ev, letter, look, task
from test_up_engine import NOW, fresh, hub as page  # noqa: F401 - fixtures
from test_up_jobs import GOAL, ask, done_job


@pytest.fixture(autouse=True)
def clean_jobs(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs, "JOBS_FILE", tmp_path / "jobs.json")
    monkeypatch.setattr(hub, "provider", "cloud")
    hub.transcript.clear()
    jobtalk._lines.clear()
    jobtalk._which.clear()
    yield
    hub.transcript.clear()


# ---------------------------------------------------------------- a local job stays on this Mac
@pytest.mark.parametrize("on", ["local", None])
def test_nothing_of_a_local_job_reaches_a_cloud_model(monkeypatch, on):
    monkeypatch.setattr(hub, "provider", "local")
    i = jobs.create("summarise the mail about my biopsy")["id"]
    jobs.log(i, "Doing: Read mail: Biopsy result")
    if on is None:                                          # saved by the version before
        rows = json.loads(jobs.JOBS_FILE.read_text())
        rows[0].pop("on")
        jobs.JOBS_FILE.write_text(json.dumps(rows))
    assert "biopsy" in jobtalk.overview()
    monkeypatch.setattr(hub, "provider", "cloud")
    assert "iopsy" not in jobtalk.overview() and "Jobs tab" in jobtalk.overview()
    jobs.finish(i, jobs.FAILED, "Failed: Biopsy")
    assert "iopsy" not in jobtalk.overview()
    with pytest.raises(RuntimeError, match="local model"):
        agents.restart(i)


# ---------------------------------------------------------------- long delete buttons
ASKS = ["I understand the consequences, delete this repository", "I understand, permanently delete this repository",
        "Leave group and permanently delete all messages", "I have read the terms, delete my account",
        "I understand what this means and want to delete my account", "I understand and wish to delete this repository",
        "Remove member and also delete their messages"]
TITLES = ["Law and Order Special Victims Unit Season 5", "Create, Read, Update, Delete in MongoDB tutorial",
          "Linked List Insert and Delete Operations in C", "Supply Chain and Purchase Management Lecture 4"]


@pytest.mark.parametrize("risk", [screen.RISK, browser.RISK])
def test_a_long_delete_button_asks_and_a_title_does_not(risk):
    assert [t for t in ASKS if not click_acts(risk, t)] == []
    assert [t for t in TITLES if click_acts(risk, t)] == []


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_the_page_judges_the_same_way():
    for risk in (screen.RISK, browser.RISK):
        src = f"const f={risk.js()};console.log(JSON.stringify({json.dumps(ASKS + TITLES)}.map(t=>f(t,'').length>0)))"
        got = json.loads(subprocess.run(["node", "-e", src], capture_output=True, text=True, check=True).stdout)
        assert got == [True] * len(ASKS) + [False] * len(TITLES)


# ---------------------------------------------------------------- his own life is not a background job
@pytest.mark.parametrize("live", [(), ("prepare questions for my interview at Infosys",),
                                  ("find a gift for mom and see what you can get in Delhi, and a movie",)])
def test_ordinary_sentences_go_to_the_model(live):
    for g in live:
        jobs.create(g)
    for line in ("cancel my job interview tomorrow", "cancel the job interview", "how is my job search going",
                 "what's the status of my job application", "resume my job hunt", "what is the travel agent doing",
                 "how are you doing", "how is mom doing", "how far is delhi", "how long is the flight to delhi",
                 "how long is the movie", "also find my keys", "also check if ravi replied",
                 "also find a good restaurant for tonight"):
        assert ask(line) is None, line
    assert all(j["status"] == jobs.RUNNING and not j.get("notes") for j in jobs.list_jobs())


def test_also_right_after_a_line_about_the_job_is_for_the_job():
    jobs.create(GOAL)
    assert ask("how is the job going") and ask("also check the battery life").startswith("Added to the job")


@pytest.mark.parametrize("line", ["tell the job to stop", "tell the laptop job to cancel"])
def test_telling_a_job_to_stop_stops_it(line):
    i = jobs.create("Compare laptop prices")["id"]
    assert ask(line).startswith("Stopped, sir") and jobs.get_job(i)["status"] == jobs.STOPPED


@pytest.mark.parametrize("line", ["stop all jobs", "kill all agents", "stop all background jobs", "stop all jobs now"])
def test_all_is_left_to_the_kill_switch(line):
    jobs.create(GOAL)
    assert ask(line) is None


# ---------------------------------------------------------------- trying again, and a damaged file
def test_the_third_try_knows_what_the_first_had_done():
    a, b, c = (jobs.create(GOAL)["id"] for _ in range(3))
    jobs.log(a, "Doing: Sent the first mail")
    jobs.log(b, "Doing: Made a note")
    jobs.set_fields(a, again=b)
    jobs.set_fields(b, again=c)
    text = agents._earlier_try(c)
    assert 0 < text.index("Sent the first mail") < text.index("Made a note")


def test_one_damaged_job_does_not_cost_the_page_the_rest():
    i = done_job()
    rows = json.loads(jobs.JOBS_FILE.read_text())
    rows += [{"id": "x1"}, "junk", {**rows[0], "id": "x2", "log": ["text", None], "approvals": None, "notes": 3, "ended_ts": None}]
    jobs.JOBS_FILE.write_text(json.dumps(rows))
    assert [jobs.public(j)["id"] for j in jobs.list_jobs()] == [i, "x2"] and jobtalk.overview()


# ---------------------------------------------------------------- suggestions
def found(**kw):
    return S.find_deadlines(data(**kw), NOW)


@pytest.mark.parametrize("subject", ["Assignment 3 released, due Friday", "Problem set 2 published, due Friday", "HW 4 due Friday",
                                     "Lab record to be submitted by Friday", "Project report (20 marks) due Friday",
                                     "Open book assignment due Friday", "OS assignment due Friday 5.30 pm"])
def test_a_mail_about_work_counts(subject):
    assert len(found(mail=[letter(subject, 0.2, score=3)])) == 1


@pytest.mark.parametrize("title", ["ML hw 3", "Water quality report", "Text mining project", "Book review essay", "Take-home assignment",
                                   "Get DBMS assignment done", "Review lecture notes", "Go through chapter 5"])
def test_a_task_that_is_work_counts(title):
    assert len(found(tasks=[task(title)])) == 1


@pytest.mark.parametrize("title", ["CS301 Midterm Exam - Operating Systems", "Final exam: Physics", "Physics exam at 10 am",
                                   "Physics Exam Room 204", "Mid-sem exam Physics", "OS Quiz 2 - Module 3"])
def test_an_exam_with_more_in_its_title_is_one(title):
    assert len(found(events=[ev(title, at(10, day=1), at(11, day=1))])) == 1


def test_only_the_very_same_finished_work_is_hidden():
    done = {**task("Physics lab report", 0), "done": True}
    assert len(found(tasks=[done, task("Physics lab report")])) == 1
    assert len(found(tasks=[{**task("OS assignment"), "done": True}, task("OS assignment 2")])) == 1
    assert found(tasks=[{**task("OS assignment 2"), "done": True}], mail=[letter("OS assignment 2 due tomorrow", 0.2, score=3)]) == []


def test_two_things_without_a_place_still_clash():
    d = data(events=[ev("Physics exam", at(10, day=1), at(13, day=1)), ev("Physics tuition", at(11, day=1), at(12, day=1))])
    assert any("overlap" in x["title"] for x in S.find_clashes(d, NOW))


@pytest.mark.parametrize("fault", ["timeout", "error"])
def test_a_yes_that_may_have_gone_through_is_not_offered_again(monkeypatch, page, fault):  # noqa: F811
    look(page, tasks=[task("Lab report")])
    x, = S.open_items()
    calls = []

    async def unclear(tool, args):
        calls.append(tool)
        if fault == "error":
            raise RuntimeError("EventKit")
        return False, "Calendar did not answer: timed out"
    monkeypatch.setattr(registry, "execute_for_yes", unclear)
    monkeypatch.setattr(personal, "calendar_rows", lambda a, b: None)
    assert "cannot tell" in asyncio.run(S.answer(x["id"], "yes", page))
    look(page, tasks=[task("Lab report")])
    assert S.open_items() == [] and len(calls) == 1
