"""On the local model nothing goes to Gemini: not a picture of the screen, not a file, not his voice, not a reply to
be read aloud. No test here reaches the network: every way out is a fake that records what it was given."""
import asyncio
import threading
import time

import pytest

from jarvis import config, settings
from jarvis.core import hub
from jarvis.tools import apps, registry, screen, whatsapp
from jarvis.tools.registry import ToolError
from jarvis.voice import charon, geminiears, live_runner


@pytest.fixture
def local(monkeypatch):
    monkeypatch.setattr(hub, "provider", "local")


@pytest.fixture
def sent(monkeypatch):
    """Everything that would have left the Mac through Gemini."""
    from google import genai
    out = []

    class Models:
        async def generate_content(self, **kw):
            out.append(kw["model"])
            return type("R", (), {"text": "a picture"})()

    class Client:
        def __init__(self, **kw):
            out.append("client")
            self.aio = type("Aio", (), {"models": Models()})()
    monkeypatch.setattr(genai, "Client", Client)
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    monkeypatch.setattr(config, "keys", lambda p: ["fake-key"] if p == "gemini" else [])
    registry._recent.clear()
    return out


def _picture(tmp_path, monkeypatch):
    async def shot():
        return b"\x89PNG"
    monkeypatch.setattr(screen, "_shot", shot)
    p = tmp_path / "a.png"
    p.write_bytes(b"\x89PNG")
    return [("look_at_screen", {}), ("view_file", {"path": str(p)})]


def test_screen_and_files_are_not_sent_on_the_local_model(local, sent, tmp_path, monkeypatch):
    for name, inp in _picture(tmp_path, monkeypatch):
        ok, out = asyncio.run(registry.execute(name, inp))
        assert not ok and "local model" in out and "switch to the cloud model" in out, (name, out)
    assert sent == []


def test_screen_and_files_still_work_on_the_cloud_model(sent, tmp_path, monkeypatch):
    for name, inp in _picture(tmp_path, monkeypatch):
        ok, out = asyncio.run(registry.execute(name, inp))
        assert ok and "a picture" in out, (name, out)


def test_the_words_offered_for_going_back_to_the_cloud_are_understood():
    from jarvis import brain
    assert brain._TO_CLOUD.match("switch to the cloud model")


def test_a_whatsapp_chat_is_not_even_opened_when_it_cannot_be_read(local, sent, monkeypatch):
    async def opened(*a, **k):
        raise AssertionError("opening a chat sends read receipts")
    monkeypatch.setattr(whatsapp, "_open_chat", opened)
    with pytest.raises(ToolError, match="local model"):
        asyncio.run(whatsapp.whatsapp_read("Maya"))


def test_speech_is_not_uploaded_on_the_local_model(local, sent, monkeypatch):
    monkeypatch.setattr(geminiears, "ask", lambda *a: sent.append("audio") or "words")
    assert not geminiears.enabled()
    assert not geminiears.wanted(0.1, -0.9, 16000, telugu=True)
    assert geminiears.transcribe(__import__("numpy").zeros(16000, dtype="int16")) == ""
    assert sent == []


def test_speech_may_still_be_uploaded_on_the_cloud_model(sent, monkeypatch):
    monkeypatch.setattr(settings, "get", lambda k, d="": d)
    assert geminiears.enabled()


def test_no_line_is_rendered_by_gemini_on_the_local_model(local, sent, monkeypatch):
    with pytest.raises(RuntimeError, match="local model"):
        asyncio.run(charon.render("your new mail says"))
    assert sent == []


def test_telugu_is_read_by_the_mac_on_the_local_model(local, monkeypatch):
    monkeypatch.setattr(settings, "get", lambda k, d="": d)
    monkeypatch.setattr(charon, "mac_pcm", lambda text, voice="": b"mac")
    pushed, cloud = [], []
    charon.speak_indic("తెలుగు", pushed.append, lambda text, on_chunk: cloud.append(text))
    assert pushed == [b"mac"] and cloud == []


def test_the_gemini_voice_gives_way_to_the_mac_voice_on_the_local_model(local, sent, monkeypatch):
    monkeypatch.setattr(charon.CharonSpeaker, "_open_out", lambda self: True)
    read, synth, done = [], [], threading.Event()

    async def never(self, gen, text, got):
        synth.append(text)
    monkeypatch.setattr(charon.CharonSpeaker, "_synth", never)
    monkeypatch.setattr(charon.CharonSpeaker, "_say_fallback", lambda self, gen, text: (read.append(text), done.set()))
    s = charon.CharonSpeaker(hub=hub)
    s.speak("You have one new mail.")
    assert done.wait(3) and read == ["You have one new mail."]
    time.sleep(0.2)                              # the warm-up started with the speaker has had its turn
    assert synth == [] and sent == [] and s.fallbacks == 0


def _claude(monkeypatch, looked: list):
    typed = []

    async def nothing(*a, **k):
        return None

    async def enter(*a, **k):
        return 0, ""

    async def click(*a, **k):
        return "it"

    async def look(question=""):
        looked.append(question)
        raise ToolError(screen.LOCAL_ONLY)

    async def paste(text):
        typed.append(text)
    monkeypatch.setattr(apps, "open_app", nothing)
    monkeypatch.setattr(apps, "paste_text", paste)
    monkeypatch.setattr(apps, "_front_app", lambda: "claude")
    monkeypatch.setattr(apps.asyncio, "sleep", nothing)
    monkeypatch.setattr(registry, "osa", enter)
    monkeypatch.setattr(screen, "click_target", click)
    monkeypatch.setattr(screen, "look_at_screen", look)
    return typed


def test_the_claude_app_still_gets_a_message_and_is_not_watched(local, monkeypatch):
    looked: list = []
    typed = _claude(monkeypatch, looked)
    out = asyncio.run(apps.ask_claude_app("hello there"))
    assert typed == ["hello there"] and out.startswith("Sent to the Claude app") and "cannot read" in out
    assert looked == []


def test_a_named_claude_chat_that_cannot_be_checked_gets_nothing(local, monkeypatch):
    typed = _claude(monkeypatch, [])
    with pytest.raises(ToolError, match="typed nothing"):
        asyncio.run(apps.ask_claude_app("hello there", chat="Homework"))
    assert typed == []


def test_a_reply_that_cannot_be_read_does_not_make_a_sent_message_look_failed(monkeypatch):
    """He switched to the local model while Jarvis was waiting for the answer: the message has gone already."""
    typed = _claude(monkeypatch, [])

    async def title():
        return "Homework"
    monkeypatch.setattr(apps, "_claude_chat_title", title)
    out = asyncio.run(apps.ask_claude_app("hello there"))
    assert typed == ["hello there"] and out.startswith("Sent to the Claude app")


def test_live_voice_does_not_start_when_he_chose_the_local_model(sent, monkeypatch):
    monkeypatch.setattr(settings, "get", lambda k, d="": "local" if k == "brain" else d)
    with pytest.raises(SystemExit, match="local model"):
        asyncio.run(live_runner.main())
    assert sent == []
