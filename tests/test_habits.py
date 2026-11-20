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


def test_streak_counts_consecutive_days(tmp_path, monkeypatch):
    import time
    now = time.time()
    rows = [{"ts": now - i * 86400, "tool": "x", "outcome": "ok"} for i in (0, 1, 2)]
    rows.append({"ts": now - 5 * 86400, "tool": "x", "outcome": "ok"})
    _log(tmp_path, monkeypatch, rows)
    assert habits.streak(now) == 3 and "3 days" in habits.streak_line(now)


def test_no_streak_line_under_three_days(tmp_path, monkeypatch):
    import time
    now = time.time()
    _log(tmp_path, monkeypatch, [{"ts": now, "tool": "x", "outcome": "ok"}])
    assert habits.streak(now) == 1 and habits.streak_line(now) is None


def test_new_feature_tips_exist():
    names = {t for t, _ in habits.FEATURES}
    assert {"set_voice", "set_colour"} <= names


def test_week_recap_counts_and_orders(tmp_path, monkeypatch):
    import time
    now = time.time()
    rows = [{"ts": now - 60, "tool": "check_mail", "outcome": "ok"}] * 3 + \
           [{"ts": now - 60, "tool": "news", "outcome": "ok"},
            {"ts": now - 20 * 86400, "tool": "news", "outcome": "ok"},
            {"ts": now - 60, "tool": "x", "outcome": "error"}]
    _log(tmp_path, monkeypatch, rows)
    out = habits.week_recap(now)
    assert "4 things" in out and out.index("check mail 3") < out.index("news 1")


def test_week_recap_empty(tmp_path, monkeypatch):
    _log(tmp_path, monkeypatch, [])
    assert "Nothing logged" in habits.week_recap()


def test_monday_recap_only_on_mondays_with_data(tmp_path, monkeypatch):
    import datetime as dt
    import time
    now = time.time()
    _log(tmp_path, monkeypatch, [{"ts": now - 60, "tool": "news", "outcome": "ok"}])
    assert "I did 1 things" in habits.monday_recap(dt.date(2026, 11, 23), now)      # a Monday
    assert habits.monday_recap(dt.date(2026, 11, 24), now) is None                # a Tuesday
    _log(tmp_path, monkeypatch, [])
    assert habits.monday_recap(dt.date(2026, 11, 23), now) is None
