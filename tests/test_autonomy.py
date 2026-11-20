import asyncio
import json

from jarvis import approvals, config, timing
from jarvis.tools import about


def test_timing_logs_gap_once(tmp_path, monkeypatch):
    monkeypatch.setattr(timing, "FILE", tmp_path / "t.jsonl")
    timing.heard()
    timing.spoken()
    timing.spoken()                       # second call with nothing heard: no extra line
    rows = [json.loads(x) for x in (tmp_path / "t.jsonl").read_text().splitlines()]
    assert len(rows) == 1 and rows[0]["to_first_word_s"] >= 0


def test_approval_skip_only_after_repeated_yes(tmp_path, monkeypatch):
    monkeypatch.setattr(approvals, "FILE", tmp_path / "a.json")
    for _ in range(4):
        approvals.record("tidy_files", True)
    assert not approvals.can_skip("tidy_files")
    approvals.record("tidy_files", True)
    assert approvals.can_skip("tidy_files")
    approvals.record("tidy_files", False)                 # one denial stops the skipping
    assert not approvals.can_skip("tidy_files")


def test_what_can_you_do_lists_on_and_off(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(about.hub, "capabilities", {g: g != "Mail" for g in about.GROUPS})
    text = asyncio.run(about._about())
    assert "Switched off: Mail." in text and "reminder" in text


def test_forget_approvals_resets(tmp_path, monkeypatch):
    monkeypatch.setattr(approvals, "FILE", tmp_path / "a.json")
    for _ in range(5):
        approvals.record("tidy_files", True)
    assert approvals.can_skip("tidy_files")
    assert "Done" in asyncio.run(about._forget_approvals())
    assert not approvals.can_skip("tidy_files")


def test_timing_summary_median(tmp_path, monkeypatch):
    monkeypatch.setattr(timing, "FILE", tmp_path / "t.jsonl")
    (tmp_path / "t.jsonl").write_text("\n".join(json.dumps({"to_first_word_s": v}) for v in (1.0, 3.0, 2.0)) + "\n")
    assert timing.summary() == {"turns": 3, "median_s": 2.0, "worst_s": 3.0}
