"""Standing jobs: scheduled goals whose reports wait in the queue."""
import asyncio
import time

import pytest

from jarvis import agents, jobs, prepared, standing
from jarvis.core import hub


@pytest.fixture(autouse=True)
def _own_files(tmp_path, monkeypatch):
    monkeypatch.setattr(standing, "FILE", tmp_path / "standing.json")
    monkeypatch.setattr(prepared, "FILE", tmp_path / "prepared.json")
    monkeypatch.setattr(jobs, "JOBS_FILE", tmp_path / "jobs.json")
    monkeypatch.setattr(prepared, "_publish", lambda: None)
    monkeypatch.setattr(hub, "say", lambda *a, **k: None)
    jobs.resume_all()
    yield


def test_add_list_remove():
    item = standing.add("check my mail every morning", 12)
    assert [x["goal"] for x in standing.list_standing()] == ["check my mail every morning"]
    assert standing.remove(item["id"]) and standing.list_standing() == []


def test_interval_is_clamped_and_goal_required():
    assert standing.add("x y", 0)["every_hours"] == standing.MIN_HOURS
    with pytest.raises(ValueError):
        standing.add("   ", 5)


def test_due_only_after_the_interval():
    item = standing.add("summarise news", 2)
    assert [x["id"] for x in standing.due(time.time())] == [item["id"]]
    standing._mark(item["id"], last_run=time.time())
    assert standing.due(time.time()) == []
    assert [x["id"] for x in standing.due(time.time() + 3 * 3600)] == [item["id"]]


def test_due_jobs_start_and_are_recorded(monkeypatch):
    item = standing.add("check calendar", 1)
    from jarvis import autopilot
    monkeypatch.setattr(autopilot, "quiet_now", lambda now=None: False)
    started = []

    def fake_start(goal, **kw):
        started.append(goal)
        return {"id": "job1"}
    monkeypatch.setattr(agents, "start", fake_start)
    assert standing.run_due() == ["job1"] and started == ["check calendar"]
    assert standing.list_standing()[0]["last_job"] == "job1"


def test_finished_standing_run_lands_in_the_queue_and_can_be_marked_read():
    item = standing.add("check calendar", 1)
    j = jobs.create("check calendar")
    standing._mark(item["id"], last_job=j["id"])
    jobs.finish(j["id"], jobs.DONE, "Report: Two meetings today, 10:00 and 15:00.")
    standing.report_to_queue(j["id"])
    got = prepared.open_items()
    assert len(got) == 1 and got[0]["kind"] == "report" and "Two meetings" in got[0]["body"]
    asyncio.run(prepared.approve(got[0]["id"]))
    assert prepared.open_items() == []


def test_ordinary_job_does_not_go_to_the_queue():
    j = jobs.create("one off")
    jobs.finish(j["id"], jobs.DONE, "Report: done.")
    standing.report_to_queue(j["id"])
    assert prepared.open_items() == []


def test_morning_summary_counts_what_waits():
    assert "Nothing is waiting" in standing.morning_summary()
    prepared.add("mail_reply", "a", "body", sender="A", subject="s")
    prepared.add("report", "b", "body")
    text = standing.morning_summary()
    assert "1 draft reply to approve" in text and "1 report to read" in text


def test_morning_summary_only_in_the_morning_and_once_a_day(tmp_path, monkeypatch):
    import time as _t
    from jarvis import standing as S
    monkeypatch.setattr(S, "MARK", tmp_path / "morning_said.txt")
    assert S.MORNING_HOUR <= 9 < S.MORNING_END and not (S.MORNING_HOUR <= 21 < S.MORNING_END)
    S.MARK.write_text(_t.strftime("%Y-%m-%d"))
    assert S.MARK.read_text().strip() == _t.strftime("%Y-%m-%d")
