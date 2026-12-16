"""Offline mode: internet drops -> local model, said aloud; returns -> back to cloud; only our own switch is undone."""
from jarvis import netwatch


class Hub:
    def __init__(self, provider="cloud"):
        self.provider, self.events, self.acts = provider, [], []

    def emit(self, t, **d):
        self.events.append((t, d))

    def activity(self, text, level="info"):
        self.acts.append(text)


def make(provider="cloud", ready=(True, ""), probes=()):
    hub, said, sw = Hub(provider), [], []

    def switch(mode, persist=True, ready=None):
        sw.append((mode, persist))
        hub.provider = mode
        return mode, "m", "line"
    seq = list(probes)
    w = netwatch.Watch(hub, switch, lambda: ready, said.append, probe=lambda: seq.pop(0))
    return w, hub, said, sw


def test_one_dropped_check_is_not_an_outage():
    w, hub, said, sw = make(probes=[False, True])
    w.step(); w.step()
    assert sw == [] and said == [] and w.online


def test_two_failures_go_local_and_say_so():
    w, hub, said, sw = make(probes=[False, False])
    w.step(); w.step()
    assert sw == [("local", False)] and w.auto and not w.online
    assert said and "local model" in said[0]
    assert ("net", {"online": False}) in hub.events


def test_back_online_returns_to_cloud():
    w, hub, said, sw = make(probes=[False, False, True])
    w.step(); w.step(); w.step()
    assert sw == [("local", False), ("cloud", False)] and not w.auto and w.online
    assert "cloud" in said[-1]


def test_user_chose_local_stays_local():
    w, hub, said, sw = make(provider="local", probes=[False, False, True])
    w.step(); w.step(); w.step()
    assert sw == [] and not w.auto


def test_local_model_not_ready_says_why_and_does_not_switch():
    w, hub, said, sw = make(ready=(False, "Ollama is not running."), probes=[False, False])
    w.step(); w.step()
    assert sw == [] and not w.auto and "not ready" in said[0]


def test_no_repeat_announcements_while_down():
    w, hub, said, sw = make(probes=[False, False, False, False])
    for _ in range(4):
        w.step()
    assert len(said) == 1 and len(sw) == 1


def test_reachable_uses_sockets(monkeypatch):
    import socket
    def boom(*a, **k): raise OSError("down")
    monkeypatch.setattr(socket, "create_connection", boom)
    assert netwatch.reachable() is False


def test_temporary_switch_is_not_remembered(monkeypatch, tmp_path):
    from jarvis import brain, config, settings
    from jarvis.core import hub
    monkeypatch.setattr(config, "SETTINGS_FILE", tmp_path / "s.json")
    import jarvis.ollama_brain as ob
    monkeypatch.setattr(ob, "ollama_ready", lambda start=False: (True, ""))
    monkeypatch.setattr(brain, "make_brain", lambda name=None, speak=None: type("B", (), {"speak": None})())
    host = brain.BrainHost()
    monkeypatch.setattr(host, "label", lambda: "local-model")
    mode, label, line = host.switch("local", persist=False)
    assert mode == "local" and settings.get("brain") == ""
    assert hub.provider == "local"
    host.switch("cloud", persist=False)
    assert hub.provider == "cloud"
    host.switch("local")                      # a switch the user asks for IS remembered
    assert settings.get("brain") == "local"
    host.switch("cloud")


def test_saved_local_choice_falls_back_to_cloud_for_this_run_when_ollama_is_off(monkeypatch):
    from jarvis import brain, settings
    from jarvis import ollama_brain
    monkeypatch.setattr(settings, "get", lambda k, d="": "local" if k == "brain" else d)
    monkeypatch.setattr(ollama_brain, "ollama_ready", lambda start=False: (False, "Ollama is not running."))
    saved = []
    monkeypatch.setattr(settings, "put", lambda k, v: saved.append((k, v)))
    host = brain.BrainHost()
    assert host.mode == "cloud" and "not ready" in host.local_note and saved == []     # his choice is not overwritten


def test_saved_local_choice_is_kept_when_ollama_is_ready(monkeypatch):
    from jarvis import brain, settings
    from jarvis import ollama_brain
    monkeypatch.setattr(settings, "get", lambda k, d="": "local" if k == "brain" else d)
    monkeypatch.setattr(ollama_brain, "ollama_ready", lambda start=False: (True, ""))
    host = brain.BrainHost()
    assert host.mode == "local" and host.local_note == ""


def test_the_reaction_happens_on_the_event_loop_not_on_a_worker_thread(monkeypatch):
    """The probe blocks, so it runs on a worker thread; but the dashboard events and the model switch must happen on
    the loop. From a worker thread the dashboard never heard 'No internet' and the brain was switched mid-request."""
    import asyncio
    import threading

    threads = []
    hub = Hub()
    hub.emit = lambda t, **d: threads.append(threading.current_thread())
    hub.activity = lambda *a, **k: threads.append(threading.current_thread())
    probes = [False, False]
    monkeypatch.setattr(netwatch, "EVERY", 0)
    real = netwatch.Watch
    monkeypatch.setattr(netwatch, "Watch", lambda *a, **k: real(*a, probe=lambda: probes.pop(0) if probes else False, **k))

    def switch(mode, persist=True):
        threads.append(threading.current_thread())
        return mode, "m", "line"

    async def go():
        task = asyncio.ensure_future(netwatch.run(hub, switch, lambda: (True, ""), None))
        for _ in range(200):
            if len(threads) >= 3:
                break
            await asyncio.sleep(0.01)
        task.cancel()
    asyncio.run(go())
    assert threads and all(t is threading.main_thread() for t in threads)


def test_the_local_model_check_runs_off_the_event_loop(monkeypatch):
    """ready() calls Ollama and can hang: it must not freeze voice, dashboard and reminders when the internet goes."""
    import asyncio
    import threading
    hub, threads, calls = Hub(), {}, []

    def ready():
        threads["ready"] = threading.current_thread()
        return True, ""

    def switch(mode, persist=True, ready=None):
        threads["switch"] = threading.current_thread()
        calls.append((mode, persist, ready))
        hub.provider = mode
        return mode, "m", "line"
    real = netwatch.Watch
    monkeypatch.setattr(netwatch, "Watch", lambda *a, **k: real(*a, probe=lambda: False, **k))
    monkeypatch.setattr(netwatch, "EVERY", 0.01)

    async def go():
        t = asyncio.create_task(netwatch.run(hub, switch, ready, None))
        await asyncio.sleep(0.3)
        t.cancel()
    asyncio.run(go())
    main = threading.main_thread()
    assert threads["ready"] is not main and threads["switch"] is main
    assert calls[0] == ("local", False, (True, ""))           # the switch used the answer instead of asking again


def test_the_host_switch_takes_a_readiness_already_checked(monkeypatch):
    """The answer checked off the loop is used as it is: Ollama is not asked again on the loop."""
    from jarvis import brain as B, ollama_brain

    def must_not_run(start=False):
        raise AssertionError("ollama_ready called on the loop")
    monkeypatch.setattr(ollama_brain, "ollama_ready", must_not_run)
    h = B.BrainHost()
    mode, _, line = h.switch("local", False, ready=(False, "Ollama is not running."))
    assert mode == "cloud" and line == "Ollama is not running."


def test_the_local_model_is_checked_once_at_the_switch_not_every_12_seconds(monkeypatch):
    import asyncio
    hub, asked = Hub(), []

    def ready():
        asked.append(1)
        return False, "not installed"            # stays offline and on the cloud model for the whole outage
    real = netwatch.Watch
    monkeypatch.setattr(netwatch, "Watch", lambda *a, **k: real(*a, probe=lambda: False, **k))
    monkeypatch.setattr(netwatch, "EVERY", 0.01)

    async def go():
        t = asyncio.create_task(netwatch.run(hub, lambda *a, **k: ("cloud", "m", "l"), ready, None))
        await asyncio.sleep(0.4)
        t.cancel()
    asyncio.run(go())
    assert len(asked) == 1


def test_an_outage_is_recorded_even_when_the_local_model_check_fails(monkeypatch):
    import asyncio
    hub = Hub()
    events = []
    hub.emit = lambda kind, **k: events.append((kind, k))

    def ready():
        raise RuntimeError("unexpected")
    real = netwatch.Watch
    monkeypatch.setattr(netwatch, "Watch", lambda *a, **k: real(*a, probe=lambda: False, **k))
    monkeypatch.setattr(netwatch, "EVERY", 0.01)
    monkeypatch.setattr(netwatch, "online", True)

    async def go():
        t = asyncio.create_task(netwatch.run(hub, lambda *a, **k: ("cloud", "m", "l"), ready, None))
        await asyncio.sleep(0.3)
        t.cancel()
    asyncio.run(go())
    assert ("net", {"online": False}) in events


def test_a_readiness_answer_is_used_once_and_not_kept_for_the_next_outage():
    w, hub, said, sw = make(probes=[False, False])
    w.step(False, (False, "stopped"))
    w.step(False, (False, "stopped"))
    assert sw == []                                          # the answer given was "not ready"
    assert w.ready is not None and w.switch is not None      # the watch's own functions are untouched
    w2, hub2, said2, sw2 = make(probes=[False, False])
    w2.step(False, (True, ""))
    w2.step(False, (True, ""))
    assert len(sw2) == 1


def test_a_hung_local_model_check_does_not_hide_the_outage(monkeypatch):
    import asyncio
    import time
    hub, events = Hub(), []
    hub.emit = lambda kind, **k: events.append((kind, k))

    def hangs():
        time.sleep(1.0)
        return True, ""
    real = netwatch.Watch
    monkeypatch.setattr(netwatch, "Watch", lambda *a, **k: real(*a, probe=lambda: False, **k))
    monkeypatch.setattr(netwatch, "EVERY", 0.01)
    monkeypatch.setattr(netwatch, "READY_TIMEOUT", 0.05)
    monkeypatch.setattr(netwatch, "online", True)

    async def go():
        t = asyncio.create_task(netwatch.run(hub, lambda *a, **k: ("cloud", "m", "l"), hangs, None))
        await asyncio.sleep(0.4)
        t.cancel()
    asyncio.run(go())
    assert ("net", {"online": False}) in events
