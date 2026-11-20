import json

from jarvis import config, habits


def _log(tmp_path, monkeypatch, rows):
    f = tmp_path / "actions.jsonl"
    f.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    monkeypatch.setattr(config, "ACTION_LOG", f)
    monkeypatch.setattr(habits, "STATE", tmp_path / "habits.json")


def test_offers_unused_feature_and_skips_used(tmp_path, monkeypatch):
    now = 1_000_000_000.0
    _log(tmp_path, monkeypatch, [{"ts": now - 60, "tool": "add_reminder", "outcome": "ok"}])
    names = {t for t, _ in habits.FEATURES}
    tip = habits.pick(names, now)
    assert tip and tip[0] != "add_reminder" and "remind me" not in tip[1]


def test_no_tip_for_tool_missing_from_registry(tmp_path, monkeypatch):
    _log(tmp_path, monkeypatch, [])
    assert habits.pick(set(), 1_000_000_000.0) is None


def test_same_tip_not_repeated_within_gap(tmp_path, monkeypatch):
    now = 1_000_000_000.0
    _log(tmp_path, monkeypatch, [])
    names = {t for t, _ in habits.FEATURES}
    first = habits.pick(names, now)
    habits.mark_shown("add_reminder", now)
    second = habits.pick(names, now + 60)
    assert first and second and second[0] != first[0]
