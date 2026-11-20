"""Voice picker: saved choice, names in any case, engine choice, live swap callback."""
from jarvis import config, settings, voices


def _isolate(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "SETTINGS_FILE", tmp_path / "s.json")
    monkeypatch.setattr(voices, "on_change", None)


def test_pick_saves_and_normalises(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    assert voices.pick("puck") == "Puck"
    assert settings.get("voice") == "Puck"
    assert voices.current() == "Puck"
    assert voices.gemini_voice() == "Puck"
    assert voices.engine() == "charon"


def test_unknown_voice_changes_nothing(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    voices.pick("Kore")
    assert voices.pick("Morgan") is None
    assert voices.current() == "Kore"


def test_local_voice_picks_local_engine(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    monkeypatch.setattr(config, "TTS_ENGINE", "charon")
    voices.pick("local")
    assert voices.engine() != "charon"


def test_pick_calls_swap(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    seen = []
    monkeypatch.setattr(voices, "on_change", lambda: seen.append(1))
    voices.pick("Fenrir")
    assert seen == [1]


def test_listing_marks_current(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    voices.pick("Aoede")
    cur = [v["name"] for v in voices.listing() if v["current"]]
    assert cur == ["Aoede"] and len(voices.listing()) == 6
