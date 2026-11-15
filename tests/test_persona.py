from jarvis import config
from jarvis.brain import SYSTEM_PROMPT, Brain


def test_sir_added_to_short_confirmations(monkeypatch):
    monkeypatch.setattr(config, "PERSONA_SIR", True)
    assert Brain._sir("Paused.") == "Paused, sir."
    assert Brain._sir("Playing Blinding Lights.") == "Playing Blinding Lights, sir."
    assert Brain._sir("Done, sir.") == "Done, sir."                       # not doubled
    long = "I need a Gemini API key. Add it to the dot env file in the project folder."
    assert Brain._sir(long) == long                                       # errors left alone


def test_sir_can_be_switched_off(monkeypatch):
    monkeypatch.setattr(config, "PERSONA_SIR", False)
    assert Brain._sir("Paused.") == "Paused."


def test_prompt_has_the_butler_persona():
    assert '"sir"' in SYSTEM_PROMPT and "dry wit" in SYSTEM_PROMPT.lower()
