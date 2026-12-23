"""Light mode (less work, no feature lost) and the speech recognition for Macs without Apple Silicon."""
import hashlib
import io
import os
import re
import subprocess
import sys
import tarfile
import time
from pathlib import Path

import numpy as np
import pytest

from jarvis import config, light, settings
from jarvis.voice import audio, geminiears, kokoro, media, stt, stt_cpu

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "jarvis" / "web"
mac = pytest.mark.skipif(sys.platform != "darwin", reason="asks macOS")
SECOND = np.zeros(16000, dtype=np.int16)


@pytest.fixture
def auto(monkeypatch, tmp_path):
    """No fixed choice, a strong and cool machine."""
    monkeypatch.delenv("JARVIS_LIGHT", raising=False)
    monkeypatch.setattr(config, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(light, "_weak", False)
    monkeypatch.setattr(light, "_ask_macos", lambda: False)
    monkeypatch.setattr(light, "_hot", {"t": 0.0, "v": False})


def test_auto_is_on_for_a_weak_machine_or_a_hot_one_and_the_choice_wins(auto, monkeypatch):
    assert light.mode() == "auto" and not light.on()
    monkeypatch.setattr(light, "_ask_macos", lambda: True)
    assert not light.on()                                   # the last answer is a moment old
    light._hot["t"] = 0.0
    assert light.on()
    settings.put("light", "off")
    assert not light.on()
    settings.put("light", "on")
    light._hot.update(t=time.time(), v=False)
    assert light.on()
    settings.put("light", "nonsense")
    assert light.mode() == "auto" and not light.on()
    monkeypatch.setattr(light, "_weak", True)
    assert light.on()


@pytest.mark.parametrize("system,machine,cores,gb,weak", [
    ("darwin", "arm64", 8, 8, False), ("darwin", "x86_64", 8, 16, True),
    ("linux", "x86_64", 4, 8, True), ("linux", "x86_64", 16, 32, False), ("darwin", "arm64", 8, 4, True)])
def test_what_counts_as_weak(auto, monkeypatch, system, machine, cores, gb, weak):
    import psutil
    monkeypatch.setattr(light, "_weak", None)
    monkeypatch.setattr(light.sys, "platform", system)
    monkeypatch.setattr(light.platform, "machine", lambda: machine)
    monkeypatch.setattr(light.os, "cpu_count", lambda: cores)
    monkeypatch.setattr(psutil, "virtual_memory", lambda: type("M", (), {"total": gb * 2 ** 30}))
    assert light.weak() is weak


def test_threads_stay_within_the_machine(auto, monkeypatch):
    monkeypatch.setattr(light.os, "cpu_count", lambda: 8)
    assert light.threads() == 4
    monkeypatch.setenv("JARVIS_LIGHT", "on")
    assert light.threads() == 2
    monkeypatch.setattr(light.os, "cpu_count", lambda: 2)
    assert light.threads() == 1


def test_the_sound_check_runs_less_often_in_light_mode(auto, monkeypatch):
    started = []
    monkeypatch.setattr(media.threading, "Thread", lambda **k: type("T", (), {"start": lambda s: started.append(1)})())
    monkeypatch.setattr(media, "_refreshing", False)
    monkeypatch.setitem(media._cache, "t", time.time() - 3)
    monkeypatch.setenv("JARVIS_LIGHT", "on")
    media.is_media_playing()
    assert not started
    monkeypatch.setenv("JARVIS_LIGHT", "off")
    media.is_media_playing()
    assert started == [1]


def test_the_voice_model_is_released_only_in_light_mode_and_only_when_quiet(auto, monkeypatch):
    monkeypatch.setattr(kokoro, "_model", object())
    monkeypatch.setattr(kokoro, "_last_use", time.time() - 3600)
    assert not kokoro.unload_idle() and kokoro._model
    monkeypatch.setenv("JARVIS_LIGHT", "on")
    monkeypatch.setattr(kokoro, "_last_use", time.time())
    assert not kokoro.unload_idle() and kokoro._model
    monkeypatch.setattr(kokoro, "_last_use", time.time() - 3600)
    assert kokoro.unload_idle() and kokoro._model is None


# ------------------------------------------------------------------ the pages
def test_the_pages_follow_light_mode():
    core, sphere, css = (WEB / "core.js").read_text(), (WEB / "core3d.js").read_text(), (WEB / "style.css").read_text()
    assert 'classList.toggle("lite"' in core and "JarvisLight.on" in sphere
    assert re.search(r"\.lite \.bar, \.lite \.panel \{ backdrop-filter: none; \}", css)
    for page in ("app.js", "notch.js"):
        js = (WEB / page).read_text()
        assert js.count("window.JarvisLight(") == 3, page              # on opening, with the readings, when it is changed
    assert "if (!visible) { running = false; return; }" in (WEB / "memory.js").read_text()


# ------------------------------------------------------------------ speech recognition on the processor
@pytest.fixture
def ears(monkeypatch, tmp_path):
    monkeypatch.setattr(stt_cpu, "DIR", tmp_path / "whisper")
    monkeypatch.setattr(config, "STT_ENGINE", "cpu")
    e = stt.make()
    e.said = {stt_cpu.ENGLISH: ("Jarvis, stop.", "en"), stt_cpu.MULTI: ("Jarvis, stop.", "en")}
    e.asked = []
    monkeypatch.setattr(e, "_hear", lambda a, name: (e.asked.append(name), e.said[name])[1])
    return e


def test_the_engine_follows_the_chip(monkeypatch):
    monkeypatch.setattr(config, "STT_ENGINE", "mlx")
    assert type(stt.make()) is stt.STT
    monkeypatch.setattr(config, "STT_ENGINE", "cpu")
    assert isinstance(stt.make(), stt_cpu.CpuSTT)


def test_a_command_is_transcribed_once_when_only_english_is_on(ears):
    assert ears.transcribe_fast(SECOND) == "Jarvis, stop."
    assert ears.fast_lp >= ears.FAST_SURE and ears.asked == [stt_cpu.ENGLISH]       # sure: no second pass over it
    ears.said[stt_cpu.ENGLISH] = ("Thank you.", "en")
    assert ears.transcribe_fast(SECOND) == ""


def test_notes_about_sounds_are_not_words():
    assert [stt_cpu.words(x) for x in ("(static)", "[Music]", "[", " . ", None, "(speaking in foreign language)")] == [""] * 6
    assert stt_cpu.words("Jarvis, (cough) stop.") == "Jarvis, stop."


def test_other_languages_go_to_gemini_when_allowed_and_are_read_here_when_not(ears, monkeypatch):
    ears._big, ears.mode = True, "multi"
    ears.said[stt_cpu.MULTI] = ("Kal mausam kaisa rahega", "hi")
    ears.said[stt_cpu.ENGLISH] = ("Call mossam", "en")
    ears.transcribe_fast(SECOND)
    assert ears.fast_lp < ears.FAST_SURE                    # the model that knows languages must hear it too
    monkeypatch.setattr(geminiears, "enabled", lambda: True)
    monkeypatch.setattr(geminiears, "transcribe", lambda a: "कल मौसम कैसा रहेगा")
    assert ears.transcribe(SECOND) == "कल मौसम कैसा रहेगा" and ears.last_lang == "cloud"
    monkeypatch.setattr(geminiears, "enabled", lambda: False)
    monkeypatch.setattr(geminiears, "transcribe", lambda a: pytest.fail("not allowed to leave this Mac"))
    assert ears.transcribe(SECOND) == "Call mossam"
    ears.said[stt_cpu.MULTI] = ("Quelle heure est-il ?", "fr")
    assert ears.transcribe(SECOND) == "Quelle heure est-il ?" and ears.last_lang == "fr"
    ears.mode, ears.asked = "en", []
    ears.transcribe(SECOND)
    assert ears.asked == [stt_cpu.ENGLISH]


def _archive(path, files):
    with tarfile.open(path, "w:bz2") as t:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
    return path.as_uri()


def test_a_model_is_used_only_when_its_checksums_are_right(ears, monkeypatch, tmp_path):
    good = {"encoder.int8.onnx": b"one", "decoder.int8.onnx": b"two", "tokens.txt": b"three"}
    monkeypatch.setitem(stt_cpu.FILES, "base.en", {k: hashlib.sha256(v).hexdigest() for k, v in good.items()})
    packed = {f"sherpa/base.en-{k}": v for k, v in good.items()}
    bad = _archive(tmp_path / "bad.tar.bz2", {**packed, "sherpa/base.en-decoder.int8.onnx": b"tampered"})
    with pytest.raises(RuntimeError, match="checksum"):
        stt_cpu.fetch("base.en", bad)
    assert not stt_cpu.ready() and not list(stt_cpu.DIR.glob("*.part"))
    with pytest.raises(RuntimeError, match="incomplete"):
        stt_cpu.fetch("base.en", _archive(tmp_path / "short.tar.bz2", {"sherpa/base.en-tokens.txt": b"three"}))
    stt_cpu.fetch("base.en", _archive(tmp_path / "ok.tar.bz2", {**packed, "../../evil.txt": b"x"}))
    assert stt_cpu.ready() and sorted(p.name for p in stt_cpu.DIR.iterdir()) == sorted(f"base.en-{k}" for k in good)
    assert not stt.multi_ready()


def test_an_idle_speech_model_is_released(ears):
    ears._models = {"base.en": object()}
    ears._last_use = time.time()
    assert not ears.unload_idle() and ears.unload_idle(now=time.time() + 3600) and not ears._models


# ------------------------------------------------------------------ installing
def test_each_kind_of_mac_gets_its_own_packages():
    lines = (ROOT / "requirements.txt").read_text().splitlines()
    for chip, has, lacks in (("arm64", {"mlx", "mlx-whisper", "onnxruntime"}, {"sherpa-onnx"}),
                             ("x86_64", {"sherpa-onnx", "onnxruntime"}, {"mlx", "mlx-whisper"})):
        got = [x.split("==")[0] for x in lines if "==" in x and not x.startswith("#")
               and ("platform_machine" not in x or f'"{chip}"' in x)]
        assert has <= set(got) and not lacks & set(got) and len(got) == len(set(got)), chip


# ------------------------------------------------------------------ on a real Mac
@mac
def test_coreaudio_answers_and_notices_a_new_device():
    before = audio.coreaudio_devices()
    assert before is not None and len(before) == 3
    t = time.time()
    for _ in range(100):
        audio.coreaudio_devices()
    assert (time.time() - t) / 100 < 0.02
    # Another program makes a sound device (a combined one, with no parts) and keeps it for three seconds.
    code = '''
import ctypes, objc, time
from Foundation import NSDictionary
lib = ctypes.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")
d = NSDictionary.dictionaryWithDictionary_({"uid": "jarvis.test.device", "name": "Jarvis test"})
n = ctypes.c_uint32(0)
r = lib.AudioHardwareCreateAggregateDevice(ctypes.c_void_p(objc.pyobjc_id(d)), ctypes.byref(n))
print(r, n.value, flush=True)
time.sleep(3)
lib.AudioHardwareDestroyAggregateDevice(n)
'''
    p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    try:
        if not p.stdout.readline().startswith("0 "):
            pytest.skip("this Mac does not allow a test device")
        end = time.time() + 2.5
        while audio.coreaudio_devices() == before and time.time() < end:
            time.sleep(0.1)
        assert audio.coreaudio_devices() != before
    finally:
        p.wait(10)
    end = time.time() + 3
    while audio.coreaudio_devices() != before and time.time() < end:
        time.sleep(0.1)
    assert audio.coreaudio_devices() == before


@mac
def test_macos_says_whether_it_is_hot():
    from Foundation import NSProcessInfo
    assert 0 <= int(NSProcessInfo.processInfo().thermalState()) <= 3 and light._ask_macos() in (True, False)


@mac
@pytest.mark.slow
def test_the_processor_engine_hears_a_spoken_command(tmp_path, monkeypatch):
    pytest.importorskip("sherpa_onnx", reason="only installed on Intel Macs")
    import wave
    wav = tmp_path / "a.wav"
    subprocess.run(["say", "-o", str(wav), "--data-format=LEI16@16000", "Jarvis, what time is it?"], check=True, timeout=60)
    with wave.open(str(wav)) as w:
        a = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    monkeypatch.setenv("JARVIS_LIGHT", "on")
    e = stt_cpu.CpuSTT()
    e.warm_up()
    t, c = time.time(), time.process_time()
    text = e.transcribe_fast(a)
    print(f"\n{os.cpu_count()} threads: {len(a) / 16000:.1f}s of speech in {time.time() - t:.2f}s "
          f"({time.process_time() - c:.2f}s of processor): {text!r}")
    assert "jarvis" in text.lower() and "time" in text.lower()
