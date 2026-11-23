"""The status line matches the raw stores in each fixture scenario."""
import time

import pytest

from jarvis import jobs, prepared, standing, status
from jarvis.core import hub


@pytest.fixture(autouse=True)
def _own_files(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs, "JOBS_FILE", tmp_path / "jobs.json")
    monkeypatch.setattr(prepared, "FILE", tmp_path / "prepared.json")
    monkeypatch.setattr(standing, "FILE", tmp_path / "standing.json")
    monkeypatch.setattr(prepared, "_publish", lambda: None)
    monkeypatch.setattr(jobs, "_publish", lambda jobs_list: None)
    yield


def test_nothing_waiting():
    s = status.summary()
    assert s["headline"] == "Nothing needs you" and s["running"] == [] and s["needs_you"] == []


def test_a_draft_is_waiting():
    prepared.add("mail_reply", "Reply to Dean", "Dear Dean", sender="Dean", subject="Fee")
    s = status.summary()
    assert s["needs_you"] == ["1 draft reply to send"] and "1 draft reply to send" in s["headline"]


def test_a_job_is_running():
    j = jobs.create("check the calendar")
    jobs.log(j["id"], "Doing: read calendar")
    s = status.summary()
    assert s["headline"] == "Working on 1 job" and s["running"][0]["goal"] == "check the calendar"


def test_a_job_waiting_for_approval_is_listed_first():
    j = jobs.create("send the reply")
    jobs.request_approval(j["id"], "send_message", {}, "send a message")
    s = status.summary()
    assert s["needs_you"][0] == "1 job step to approve" and s["headline"].startswith("1 job step")


def test_a_finished_job_counts_for_today():
    j = jobs.create("summarise news")
    jobs.finish(j["id"], jobs.DONE, "Report: done.")
    assert status.summary()["done_today"] == 1
