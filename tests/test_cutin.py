"""Natural cut-in: a clear voice over Jarvis's own speech stops him at once, without his name."""
import numpy as np

from jarvis.core import Hub
from jarvis.voice import controller as C


class FakeSpeaker:
    def __init__(self):
        self.is_speaking = True
        self.speaking_until = 0.0
        self.stops = 0
        self.hub = None
        self.use_hub = False

    def speak(self, text):
        pass

    def stop(self):
        self.stops += 1
        self.is_speaking = False


class NoStt:
    def transcribe_fast(self, a):
        return ""


def _frame(level):
    rng = np.random.default_rng(0)
    return (rng.standard_normal(C.FRAME) * level).astype(np.int16)


def test_loud_voice_over_speech_cuts_in_and_is_queued(monkeypatch):
    monkeypatch.setattr(C, "CUT_IN", True)                  # cut-in is off by default
    monkeypatch.setattr(C, "HALF_DUPLEX", False)            # this test checks the cut-in, which needs the mic during speech
    spk = FakeSpeaker()
    quiet = [_frame(40) for _ in range(20)]                  # his own echo: low level while he talks
    voice = [_frame(4000) for _ in range(12)]                 # the user talking over him
    vc = C.VoiceController(frame_source=quiet + voice, speaker=spk, stt=NoStt(), hub=Hub(), use_hotkey=False,
                           wake=None)
    vc._frame_loop_inner()
    queued = []
    while not vc._uq.empty():
        queued.append(vc._uq.get())
    cut = [u for u in queued if getattr(u, "cut", False)]
    assert spk.stops >= 1, "the speech was not stopped"
    assert cut, "no cut-in utterance was queued"


def test_echo_level_alone_does_not_cut_in(monkeypatch):
    spk = FakeSpeaker()
    echo = [_frame(60) for _ in range(40)]                    # steady echo, no user voice
    vc = C.VoiceController(frame_source=echo, speaker=spk, stt=NoStt(), hub=Hub(), use_hotkey=False, wake=None)
    vc._frame_loop_inner()
    queued = []
    while not vc._uq.empty():
        queued.append(vc._uq.get())
    assert spk.stops == 0
    assert not [u for u in queued if getattr(u, "cut", False)]


def test_cut_in_without_name_reaches_the_brain(monkeypatch):
    from jarvis.voice.controller import Utterance
    spk = FakeSpeaker()
    vc = C.VoiceController(frame_source=[], speaker=spk, stt=NoStt(), hub=Hub(), use_hotkey=False, wake=None)
    acted = []
    vc._act = lambda text, via: acted.append((text, via))
    vc.stt = type("S", (), {"transcribe_fast": lambda self, a: "no wait, make it nine thirty",
                             "transcribe": lambda self, a: "no wait, make it nine thirty",
                             "fast_lp": -9.0, "FAST_SURE": -0.5, "last_lp": 0, "last_lang": "", "mode": "en"})()
    u = Utterance(frames=[_frame(4000)] * 6, scores=[0.0] * 6, ptt=False, busy=True, speaking=True,
                  t_start=0.0, t_end=1.0, barge=True, cut=True)
    vc._handle(u)
    assert acted and acted[0][1] == "cut" and "nine thirty" in acted[0][0]
