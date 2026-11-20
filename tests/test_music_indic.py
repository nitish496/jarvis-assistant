import asyncio

import pytest

from jarvis.tools import music, registry


@pytest.fixture
def calls(monkeypatch):
    seen = []

    async def fake(name, args):
        seen.append((name, args))
        return True, "done"
    monkeypatch.setattr(registry, "execute", fake)
    return seen


@pytest.mark.parametrize("phrase,tool,reply", [
    ("పాట ఆపు", "pause_music", "సరే సర్."),
    ("నెక్స్ట్ సాంగ్", "next_track", "సరే సర్."),
    ("సౌండ్ పెంచు", "set_volume", "సరే సర్."),
    ("गाना रोको", "pause_music", "ठीक है।"),
    ("अगला गाना", "next_track", "ठीक है।"),
    ("आवाज़ कम करो", "set_volume", "ठीक है।"),
    ("pause the music", "pause_music", "Paused."),
])
def test_music_commands_in_three_languages(calls, phrase, tool, reply):
    assert asyncio.run(music.try_direct(phrase)) == reply
    assert calls[0][0] == tool


def test_not_a_music_command_goes_to_the_model(calls):
    assert asyncio.run(music.try_direct("నాకు టైమ్ చెప్పు")) is None and not calls
