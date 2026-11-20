"""Cloud ears: when a clip is sent, what is sent, how replies are tidied, the off switch."""
import io
import wave

import numpy as np

from jarvis import config, settings
from jarvis.voice import geminiears as G

CLIP = np.zeros(16000 * 2, dtype=np.int16)


def _on(monkeypatch, tmp_path, val="on"):
    monkeypatch.setattr(config, "SETTINGS_FILE", tmp_path / "s.json")
    monkeypatch.setattr(config, "keys", lambda p: ["k1", "k2"] if p == "gemini" else [])
    settings.put("cloud_ears", val)


def test_clear_english_never_sent(monkeypatch, tmp_path):
    _on(monkeypatch, tmp_path)
    assert not G.wanted(0.95, -0.9, len(CLIP), telugu=False)
    assert not G.wanted(0.80, -0.9, len(CLIP), telugu=True)


def test_telugu_sent_even_when_whisper_is_confident(monkeypatch, tmp_path):
    _on(monkeypatch, tmp_path)
    assert G.wanted(0.1, -0.1, len(CLIP), telugu=True)


def test_unsure_other_language_sent(monkeypatch, tmp_path):
    _on(monkeypatch, tmp_path)
    assert G.wanted(0.1, -0.8, len(CLIP), telugu=False)
    assert not G.wanted(0.1, -0.2, len(CLIP), telugu=False)       # sure of its own reading, not Telugu
    assert not G.wanted(0.6, -0.9, len(CLIP), telugu=False)       # English with someone talking over it: stays local


def test_length_limits(monkeypatch, tmp_path):
    _on(monkeypatch, tmp_path)
    assert not G.wanted(0.1, -0.9, 16000 // 4, telugu=True)         # a click, not speech
    assert not G.wanted(0.1, -0.9, 16000 * 40, telugu=True)         # long: slow local way


def test_off_switch_and_no_key(monkeypatch, tmp_path):
    _on(monkeypatch, tmp_path, "off")
    assert not G.wanted(0.1, -0.9, len(CLIP), telugu=True)
    _on(monkeypatch, tmp_path, "on")
    monkeypatch.setattr(config, "keys", lambda p: [])
    assert not G.wanted(0.1, -0.9, len(CLIP), telugu=True)


def test_wav_is_16k_mono():
    w = wave.open(io.BytesIO(G.wav_bytes(CLIP)))
    assert (w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()) == (1, 2, 16000, len(CLIP))


def test_tidy_drops_refusals_and_quotes():
    assert G._tidy('  "ఈరోజు వాతావరణం ఎలా ఉంది?"  ') == "ఈరోజు వాతావరణం ఎలా ఉంది?"
    assert G._tidy("Sorry, I can't hear that") == "" and G._tidy("nothing") == "" and G._tidy("") == ""


def test_second_key_used_when_first_fails(monkeypatch, tmp_path):
    _on(monkeypatch, tmp_path)
    seen = []

    monkeypatch.setattr(config, "GEMINI_BACKUPS", [])

    def fake(a, key, model=None):
        seen.append(key)
        if key == "k1":
            raise RuntimeError("busy")
        return "హలో"
    monkeypatch.setattr(G, "ask", fake)
    assert G.transcribe(CLIP) == "హలో" and seen == ["k1", "k2"]


def test_busy_main_model_falls_to_backup(monkeypatch, tmp_path):
    _on(monkeypatch, tmp_path)
    monkeypatch.setattr(config, "GEMINI_MODEL", "main")
    monkeypatch.setattr(config, "GEMINI_BACKUPS", ["main", "backup"])
    seen = []

    def fake(a, key, model=None):
        seen.append(model)
        if model is None:
            raise RuntimeError("503")
        return "ok"
    monkeypatch.setattr(G, "ask", fake)
    assert G.transcribe(CLIP) == "ok" and seen == [None, "backup"]


def test_at_most_three_calls(monkeypatch, tmp_path):
    _on(monkeypatch, tmp_path)
    monkeypatch.setattr(config, "keys", lambda p: ["a", "b", "c", "d"])
    monkeypatch.setattr(config, "GEMINI_BACKUPS", ["x", "y"])
    n = []
    monkeypatch.setattr(G, "ask", lambda a, k, m=None: (n.append(1), (_ for _ in ()).throw(RuntimeError("x")))[1])
    assert G.transcribe(CLIP) == "" and len(n) == 3


def test_all_keys_fail_gives_empty(monkeypatch, tmp_path):
    _on(monkeypatch, tmp_path)
    monkeypatch.setattr(G, "ask", lambda a, k, m=None: (_ for _ in ()).throw(RuntimeError("down")))
    assert G.transcribe(CLIP) == "" and G.last_error == "RuntimeError"


def test_foreign_script_detection():
    assert G.foreign_script("ఈరోజు వాతావరణం") and G.foreign_script("明日の朝") and G.foreign_script("नमस्ते दोस्त")
    assert not G.foreign_script("What time is it?") and not G.foreign_script("Quel temps fait-il à Paris") and not G.foreign_script("ñ é ü")


def test_sure_foreign_language_decoded_locally():
    from jarvis.voice.stt import STT
    s = STT()
    s.last_probs = {"fr": 0.97, "en": 0.01}
    assert s.sure_foreign() == "fr"
    s.last_probs = {"fr": 0.45, "en": 0.4}             # not sure enough
    assert s.sure_foreign() == ""
    s.last_probs = {"te": 0.9, "en": 0.01}             # Indian languages go to Gemini instead
    assert s.sure_foreign() == ""
    s.last_probs = {"ta": 0.69, "hi": 0.13}
    assert s.sure_foreign() == ""
    s.last_probs = {}
    assert s.sure_foreign() == ""


def test_a_stalled_first_attempt_is_raced_not_waited_for(monkeypatch, tmp_path):
    import time
    _on(monkeypatch, tmp_path)
    monkeypatch.setattr(config, "GEMINI_BACKUPS", [])
    monkeypatch.setattr(G, "STAGGER", 0.1)
    seen = []

    def fake(a, key, model=None):
        seen.append(key)
        if key == "k1":
            time.sleep(2.0)                    # a stalled request
            return "late"
        return "హలో"
    monkeypatch.setattr(G, "ask", fake)
    t = time.time()
    assert G.transcribe(CLIP) == "హలో" and time.time() - t < 1.0 and seen == ["k1", "k2"]


def test_fast_first_attempt_starts_no_second(monkeypatch, tmp_path):
    _on(monkeypatch, tmp_path)
    monkeypatch.setattr(G, "STAGGER", 0.5)
    seen = []
    monkeypatch.setattr(G, "ask", lambda a, k, m=None: (seen.append(k), "ok")[1])
    assert G.transcribe(CLIP) == "ok" and seen == ["k1"]


def test_cloud_result_waits_only_for_the_budget():
    import time
    from concurrent.futures import ThreadPoolExecutor
    from jarvis.voice import stt
    ex = ThreadPoolExecutor(2)
    slow = ex.submit(lambda: (time.sleep(2.0), "late")[1])
    t = time.time()
    assert stt.cloud_result(slow, time.time(), budget=0.2) == "" and time.time() - t < 1.0      # too slow: the local reading stands
    fast = ex.submit(lambda: "హలో")
    assert stt.cloud_result(fast, time.time(), budget=1.0) == "హలో"
    boom = ex.submit(lambda: (_ for _ in ()).throw(RuntimeError("down")))
    assert stt.cloud_result(boom, time.time(), budget=1.0) == ""
    ex.shutdown(wait=False)
