"""A stream that starts and then goes silent: use what arrived, or ask again if nothing useful came yet."""
import asyncio
from types import SimpleNamespace as NS

import pytest

from jarvis.gemini_brain import GeminiBrain, _Stalled


def chunk(text="", call=None, finish=None):
    part = NS(text=text, thought=False, function_call=call)
    return NS(candidates=[NS(finish_reason=NS(name=finish) if finish else None, content=NS(parts=[part]))])


class Said(GeminiBrain):
    """Plays scripted attempts: each is a list of chunks, ending in 'stall' to go silent."""
    def __init__(self, attempts):
        super().__init__(client=object(), speak=lambda t: None)
        self.attempts, self.calls, self.spoken = list(attempts), 0, []

    async def _chunks(self, client):
        script = self.attempts[self.calls]
        self.calls += 1
        for item in script:
            if item == "stall":
                raise _Stalled()
            yield item

    def _say_chunk(self, sent, raw=False):
        self.spoken.append(sent)


def run(b):
    return asyncio.run(b._stream_once(object()))


def test_text_then_stall_uses_what_arrived():
    b = Said([[chunk("The week is clear, sir. Nothing at all"), "stall"]])
    parts, finish = run(b)
    assert b.calls == 1 and "".join(b.spoken).startswith("The week is clear")
    assert any("Nothing at all" in s for s in b.spoken)             # the unfinished sentence is still said


def test_tool_call_then_stall_keeps_the_call():
    call = NS(name="good_night", args={})
    b = Said([[chunk(call=call), "stall"]])
    parts, finish = run(b)
    assert b.calls == 1 and any(getattr(p, "function_call", None) for p in parts)


def test_stall_before_any_answer_asks_again_once_and_says_nothing_twice():
    b = Said([["stall"], [chunk("Done, sir.")]])
    parts, finish = run(b)
    assert b.calls == 2 and b.spoken == ["Done, sir."]


def test_two_empty_stalls_give_up_with_a_timeout():
    b = Said([["stall"], ["stall"]])
    with pytest.raises(asyncio.TimeoutError):
        run(b)
    assert b.calls == 2


def test_real_chunks_raises_stalled_when_the_hedge_winner_goes_quiet(monkeypatch):
    class Hang:
        def __aiter__(self):
            return self

        async def __anext__(self):
            await asyncio.sleep(5)

    b = GeminiBrain(client=object(), speak=lambda t: None)
    b.STALL = 0.1

    async def fake_hedged():
        return Hang(), chunk("Hello")
    b._hedged = fake_hedged
    seen = []

    async def go():
        async for c in b._chunks(object()):
            seen.append(c)

    with pytest.raises(_Stalled):
        asyncio.run(go())
    assert len(seen) == 1
