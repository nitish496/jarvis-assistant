import json

from jarvis import config, routines


def _log(tmp_path, monkeypatch, sessions):
    rows, t = [], 1_000_000_000.0
    for tools in sessions:
        for tool in tools:
            t += 60
            rows.append({"ts": t, "tool": tool, "outcome": "ok"})
        t += 3600                                # a new session, an hour later
    f = tmp_path / "actions.jsonl"
    f.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    monkeypatch.setattr(config, "ACTION_LOG", f)
    monkeypatch.setattr(routines, "STATE", tmp_path / "routines.json")
    return t


def test_repeated_pair_becomes_candidate(tmp_path, monkeypatch):
    now = _log(tmp_path, monkeypatch, [["news", "weather"]] * 3)
    cands = routines.candidates(now)
    assert ("news", "weather") in cands


def test_one_off_pair_not_suggested(tmp_path, monkeypatch):
    now = _log(tmp_path, monkeypatch, [["news", "weather"], ["news", "weather"]])
    assert ("news", "weather") not in routines.candidates(now)


def test_ask_first_tools_never_suggested(tmp_path, monkeypatch):
    now = _log(tmp_path, monkeypatch, [["read_mail", "send_mail"]] * 4)
    assert all("send_mail" not in g for g in routines.candidates(now))


def test_offer_once_a_month(tmp_path, monkeypatch):
    now = _log(tmp_path, monkeypatch, [["news", "weather"]] * 3)
    names = {"news", "weather"}
    g = routines.offer(names, now)
    assert g == ("news", "weather")
    routines.mark_offered(g, now)
    assert routines.offer(names, now + 60) is None
    assert routines.line(g).startswith("You often do news, then weather.")


def test_offer_then_save_last(tmp_path, monkeypatch):
    import asyncio
    from jarvis import recipes
    from jarvis.tools import recipe_tools
    monkeypatch.setattr(recipes, "DIR", tmp_path / "skills")
    monkeypatch.setattr(routines, "STATE", tmp_path / "routines.json")
    routines.mark_offered(("news", "weather"))
    assert routines.last_offered() == ("news", "weather")
    out = asyncio.run(recipe_tools._save_routine("morning"))
    assert out.startswith("Saved as")
