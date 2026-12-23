"""Telugu and Hindi speech: the Gemini voice by default, streamed so it starts early; the Mac voice only as a rescue or by choice."""
import shutil
import time

import pytest

from jarvis import settings
from jarvis.voice import charon


@pytest.fixture(autouse=True)
def _defaults(monkeypatch):
    monkeypatch.setattr(settings, "get", lambda k, d="": d)


def test_gemini_is_the_default_and_the_mac_voice_is_opt_in(monkeypatch):
    assert charon.indic_quick() is False
    monkeypatch.setattr(settings, "get", lambda k, d="": "quick" if k == "indic_voice" else d)
    assert charon.indic_quick() is True


@pytest.mark.skipif(shutil.which("say") is None, reason="needs the Mac's say command")
def test_the_mac_voice_makes_real_sound_for_telugu_and_hindi():
    for text in ("రేపు మీకు ప్రత్యేకంగా ఏమీ లేవు.", "आज का मौसम धुंधला है।"):
        try:
            pcm = charon.mac_pcm(text)
        except RuntimeError as e:
            pytest.skip(str(e))                 # a build machine without the data for these voices
        assert len(pcm) / 48000 > 1.0           # 24 kHz, 16-bit mono: 48000 bytes a second


def test_a_mac_voice_that_reads_almost_nothing_counts_as_failed(monkeypatch):
    import subprocess
    import wave
    seconds = [0.3]

    def say(cmd, **kw):
        with wave.open(cmd[cmd.index("-o") + 1], "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000)
            w.writeframes(b"\1\0" * int(24000 * seconds[0]))
    monkeypatch.setattr(subprocess, "run", say)
    with pytest.raises(RuntimeError, match="installed"):
        charon.mac_pcm("రేపు మీకు ప్రత్యేకంగా ఏమీ లేవు.")
    assert len(charon.mac_pcm("అవును.")) == 14400                # one short word really is that short
    seconds[0] = 2.0
    assert len(charon.mac_pcm("రేపు మీకు ప్రత్యేకంగా ఏమీ లేవు.")) == 96000


def test_gemini_sound_is_pushed_as_it_arrives_not_after_the_whole_sentence():
    pushed, stamps = [], []

    def cloud(text, on_chunk):
        for i in range(3):
            on_chunk(b"chunk%d" % i)
            time.sleep(0.15)
    t = time.time()
    charon.speak_indic("తెలుగు", lambda b: (pushed.append(b), stamps.append(time.time() - t)), cloud)
    assert pushed == [b"chunk0", b"chunk1", b"chunk2"] and stamps[0] < 0.1       # the first piece did not wait for the last


def test_nothing_from_gemini_means_the_mac_voice_reads_the_sentence(monkeypatch):
    monkeypatch.setattr(charon, "mac_pcm", lambda text, voice="": b"mac")
    pushed = []

    def boom(text, on_chunk):
        raise RuntimeError("503")
    charon.speak_indic("తెలుగు", pushed.append, boom)
    assert pushed == [b"mac"]


def test_a_stalled_gemini_is_given_up_on_and_late_sound_never_plays(monkeypatch):
    monkeypatch.setattr(charon, "mac_pcm", lambda text, voice="": b"mac")
    monkeypatch.setattr(charon, "CLOUD_LIMIT", 0.2)
    pushed = []

    def stalled(text, on_chunk):
        time.sleep(0.6)
        on_chunk(b"late")                      # arrives after we gave up
    t = time.time()
    charon.speak_indic("తెలుగు", pushed.append, stalled)
    assert time.time() - t < 1.0 and pushed == [b"mac"]
    time.sleep(0.8)
    assert pushed == [b"mac"]                  # the late chunk was dropped


def test_partial_gemini_sound_is_kept_and_not_repeated_in_the_mac_voice(monkeypatch):
    monkeypatch.setattr(charon, "mac_pcm", lambda text, voice="": b"mac")
    pushed = []

    def breaks_midway(text, on_chunk):
        on_chunk(b"part")
        raise ConnectionError("dropped")
    charon.speak_indic("తెలుగు", pushed.append, breaks_midway)
    assert pushed == [b"part"]


def test_choosing_quick_uses_the_mac_voice_and_never_asks_gemini(monkeypatch):
    monkeypatch.setattr(settings, "get", lambda k, d="": "quick" if k == "indic_voice" else d)
    monkeypatch.setattr(charon, "mac_pcm", lambda text, voice="": b"mac")
    pushed = []

    def cloud(text, on_chunk):
        raise AssertionError("Gemini must not be asked")
    charon.speak_indic("తెలుగు", pushed.append, cloud)
    assert pushed == [b"mac"]


def test_render_stops_at_generation_complete_not_turn_complete():
    import inspect
    src = inspect.getsource(charon.render)
    assert "generation_complete" in src and "on_chunk" in src
