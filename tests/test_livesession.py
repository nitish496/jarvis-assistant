"""Live voice transport, tested with a fake socket (no network, no mic)."""
import asyncio
import types as pytypes

import pytest

pytest.importorskip("google.genai")

from jarvis.voice import livesession as ls  # noqa: E402


def _msg(**kw):
    return pytypes.SimpleNamespace(**{"server_content": None, "tool_call": None, **kw})


def _sc(**kw):
    base = {"interrupted": False, "turn_complete": False, "input_transcription": None,
            "output_transcription": None, "model_turn": None}
    base.update(kw)
    return pytypes.SimpleNamespace(**base)


class FakeSession:
    def __init__(self, turns):
        self.turns = turns          # list of turns; each turn is a list of messages
        self.sent_audio = []
        self.tool_responses = []

    async def send_realtime_input(self, audio=None, **_):
        self.sent_audio.append(audio.data)

    async def send_tool_response(self, function_responses=None, **_):
        self.tool_responses.extend(function_responses)

    async def receive(self):
        if not self.turns:
            # Nothing more from the model: end the call by cancelling the receive loop.
            raise asyncio.CancelledError()
        for m in self.turns.pop(0):
            yield m


async def _mic(chunks):
    for c in chunks:
        yield c
        await asyncio.sleep(0)
    await asyncio.sleep(10)        # keep the mic open; the test ends the run


def _run(session, mic_chunks=(b"\x01\x00",), tool=None, timeout=2.0):
    played, said, states, interrupts = [], [], [], []
    calls = []

    async def run_tool(name, args):
        calls.append((name, args))
        return tool(name, args) if tool else "done"

    lsn = ls.LiveSession(session, _mic(list(mic_chunks)), played.append, run_tool,
                         lambda who, text: said.append((who, text)),
                         on_interrupt=lambda: interrupts.append(1), on_state=states.append)

    async def go():
        try:
            await asyncio.wait_for(lsn.run(), timeout)
        except (asyncio.CancelledError, asyncio.TimeoutError):
            pass
    asyncio.run(go())
    return lsn, played, said, states, interrupts, calls


def test_audio_out_is_played_and_turn_ends_listening():
    s = FakeSession([[_msg(server_content=_sc(model_turn=pytypes.SimpleNamespace(
        parts=[pytypes.SimpleNamespace(inline_data=pytypes.SimpleNamespace(data=b"abc"))])))],
        [_msg(server_content=_sc(turn_complete=True))]])
    _, played, _, states, _, _ = _run(s)
    assert played == [b"abc"]
    assert "speaking" in states and states[-1] in ("listening", "closed")


def test_transcripts_are_reported_per_turn():
    s = FakeSession([[
        _msg(server_content=_sc(input_transcription=pytypes.SimpleNamespace(text="what time "))),
        _msg(server_content=_sc(input_transcription=pytypes.SimpleNamespace(text="is it"))),
        _msg(server_content=_sc(output_transcription=pytypes.SimpleNamespace(text="Half past nine."), turn_complete=True)),
    ]])
    _, _, said, _, _, _ = _run(s)
    assert ("user", "what time is it") in said
    assert ("jarvis", "Half past nine.") in said


def test_tool_call_runs_through_runner_and_is_answered_on_the_socket():
    call = pytypes.SimpleNamespace(id="c1", name="battery", args={"x": 1})
    s = FakeSession([[_msg(tool_call=pytypes.SimpleNamespace(function_calls=[call]))]])
    lsn, _, _, _, _, calls = _run(s, tool=lambda n, a: "Battery 80 percent")
    assert calls == [("battery", {"x": 1})]
    assert lsn.tool_calls == 1
    assert s.tool_responses[0].id == "c1"
    assert s.tool_responses[0].response == {"result": "Battery 80 percent"}


def test_failing_tool_still_gets_an_answer():
    call = pytypes.SimpleNamespace(id="c2", name="boom", args={})
    s = FakeSession([[_msg(tool_call=pytypes.SimpleNamespace(function_calls=[call]))]])

    def bad(name, args):
        raise RuntimeError("nope")
    _, _, _, _, _, _ = _run(s, tool=bad)
    assert s.tool_responses[0].response["result"].startswith("Failed: RuntimeError")


def test_cut_in_stops_playback_and_flushes_partial_reply():
    s = FakeSession([[
        _msg(server_content=_sc(output_transcription=pytypes.SimpleNamespace(text="Sure, the"))),
        _msg(server_content=_sc(interrupted=True)),
    ]])
    _, _, said, states, interrupts, _ = _run(s)
    assert interrupts == [1]
    assert ("jarvis", "Sure, the") in said
    assert "listening" in states


def test_mic_audio_is_sent_at_16k_mime():
    s = FakeSession([])
    lsn = ls.LiveSession(s, _mic([b"\x00\x01", b"\x02\x03"]), lambda b: None, None, lambda w, t: None)

    async def go():
        task = asyncio.create_task(lsn._send_mic())
        await asyncio.sleep(0.05)
        task.cancel()
    asyncio.run(go())
    assert s.sent_audio[:2] == [b"\x00\x01", b"\x02\x03"]


def test_declarations_strip_registry_shape():
    d = ls.tool_declarations([{"name": "battery", "description": "Reads it.", "input_schema": {"type": "object"}}])
    assert d == [{"name": "battery", "description": "Reads it.", "parameters_json_schema": {"type": "object"}}]


def test_config_has_audio_out_and_transcripts():
    cfg = ls.live_config("Be brief.", [], "Charon")
    assert cfg.response_modalities == ["AUDIO"]
    assert cfg.input_audio_transcription is not None
    assert cfg.output_audio_transcription is not None
    assert cfg.tools is None


class ClosedSession(FakeSession):
    """A socket that has closed: every receive() pass ends at once with nothing."""
    async def receive(self):
        if self.turns:
            for m in self.turns.pop(0):
                yield m


def test_closed_socket_ends_the_call_instead_of_spinning():
    s = ClosedSession([[_msg(server_content=_sc(turn_complete=True))]])
    lsn, played, said, states, _, _ = _run(s, timeout=1.0)
    assert states[-1] == "closed"


def test_go_away_ends_the_call():
    s = FakeSession([[_msg(go_away=pytypes.SimpleNamespace(time_left="5s"))], [_msg(server_content=_sc())]])
    _, _, _, states, _, _ = _run(s, timeout=1.0)
    assert states[-1] == "closed" and len(s.turns) == 1      # the second turn was never read


def test_mic_failure_ends_the_call_with_the_error():
    async def broken_mic():
        yield b"\x01\x00"
        raise OSError("mic unplugged")

    async def go():
        lsn = ls.LiveSession(_Waiting(), broken_mic(), lambda b: None,
                             lambda n, a: asyncio.sleep(0, "x"), lambda w, t: None)
        await asyncio.wait_for(lsn.run(), 1.0)
    with pytest.raises(OSError):
        asyncio.run(go())


class _Waiting(FakeSession):
    def __init__(self):
        super().__init__([])

    async def receive(self):
        await asyncio.sleep(5)
        yield _msg()


def test_slow_tool_does_not_stop_the_call_being_read():
    import time as _t
    order = []

    async def slow(name, args):
        await asyncio.sleep(0.3)
        order.append("tool done")
        return "ok"
    s = FakeSession([[_msg(tool_call=pytypes.SimpleNamespace(function_calls=[
        pytypes.SimpleNamespace(id="1", name="x", args={})]))],
        [_msg(server_content=_sc(output_transcription=pytypes.SimpleNamespace(text="still here"), turn_complete=True))]])
    said = []
    lsn = ls.LiveSession(s, _mic([]), lambda b: None, slow, lambda w, t: (said.append(t), order.append("heard")))

    async def go():
        try:
            await asyncio.wait_for(lsn.run(), 2.0)
        except (asyncio.CancelledError, asyncio.TimeoutError):
            pass
    asyncio.run(go())
    assert order[0] == "heard" and "tool done" in order and len(s.tool_responses) == 1


def test_speaker_cut_drops_queued_audio():
    pytest.importorskip("numpy")
    from jarvis.voice import live_runner as lr
    written = []

    class Out:
        def write(self, b):
            import time as _t
            _t.sleep(0.01)
            written.append(len(b))
    sp = lr.Speaker(Out())
    sp.play(b"\x00" * (lr.Speaker.PIECE * 50))          # one second of speech
    import time as _t
    _t.sleep(0.05)
    sp.cut()
    _t.sleep(0.1)
    n = len(written)
    _t.sleep(0.1)
    assert len(written) == n and n < 50                  # nothing more after the cut
    sp.close()


def test_tools_that_need_an_ok_are_refused_at_once_in_live_mode():
    pytest.importorskip("numpy")
    from jarvis.voice import live_runner as lr
    import jarvis.tools  # noqa: F401
    assert "needs the user's OK" in asyncio.run(lr.needs_ok_refusal("send_mail", {}))
    assert asyncio.run(lr.needs_ok_refusal("get_time", {})) is None


def test_speaker_close_waits_for_the_playback_thread():
    pytest.importorskip("numpy")
    from jarvis.voice import live_runner as lr

    class Out:
        def write(self, b):
            pass
    sp = lr.Speaker(Out())
    sp.close()
    assert not sp._t.is_alive()


def test_a_tool_answer_that_fails_to_send_is_reported():
    said = []
    sess = ls.LiveSession.__new__(ls.LiveSession)
    sess._tools = set()
    sess.say = lambda who, text: said.append(text)

    async def go():
        async def boom():
            raise ConnectionError("socket closed")
        t = asyncio.create_task(boom())
        sess._tools.add(t)
        t.add_done_callback(sess._tool_done)
        await asyncio.gather(t, return_exceptions=True)
        await asyncio.sleep(0)
    asyncio.run(go())
    assert said and "ConnectionError" in said[0] and not sess._tools


def test_live_mode_runs_what_normal_jarvis_runs_without_asking(tmp_path, monkeypatch):
    pytest.importorskip("numpy")
    from jarvis import approvals
    from jarvis.voice import live_runner as lr
    import jarvis.tools  # noqa: F401
    monkeypatch.setattr(approvals, "FILE", tmp_path / "a.json")
    assert asyncio.run(lr.needs_ok_refusal("quit_app", {"name": "Notes"}))          # asks: refused in live mode
    for _ in range(approvals.AFTER):
        approvals.record("quit_app", True)
    assert asyncio.run(lr.needs_ok_refusal("quit_app", {"name": "Notes"})) is None  # learned yes: runs, as normally
    assert asyncio.run(lr.needs_ok_refusal("send_mail", {}))                         # never learned
