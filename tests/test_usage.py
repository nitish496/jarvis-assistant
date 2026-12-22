"""The cost meter: tokens become dollars per model, a month adds up, the budget warns once and then saves money."""
import time
from types import SimpleNamespace as NS

import pytest

from jarvis import config, usage

NOW = time.mktime((2026, 12, 15, 12, 0, 0, 0, 0, -1))


@pytest.fixture(autouse=True)
def tmp_usage(tmp_path, monkeypatch):
    monkeypatch.setattr(usage, "FILE", tmp_path / "usage.json")
    monkeypatch.setattr(usage, "_warned", {"month": "", "level": 0})
    monkeypatch.delenv("JARVIS_MONTHLY_BUDGET", raising=False)


def test_tokens_become_dollars_at_each_models_price():
    usage.record("claude-opus-5-5", NS(input_tokens=1_000_000, output_tokens=100_000, cache_read_input_tokens=0,
                                       cache_creation_input_tokens=0), now=NOW)
    assert usage.spent("month", NOW) == pytest.approx(4.0 + 2.0)
    usage.record("claude-haiku-5-5", {"input_tokens": 2_000_000, "output_tokens": 0,
                                      "cache_read_input_tokens": 1_000_000}, now=NOW)
    assert usage.spent("day", NOW) == pytest.approx(6.0 + 0.2 + 0.01)


def test_cache_writes_and_dated_or_prefixed_ids_are_priced():
    assert usage.cost("claude-haiku-4-5-20251001", {"in": 1_000_000}) == pytest.approx(1.0)
    assert usage.cost("us.anthropic.claude-sonnet-5-5", {"cache_write": 1_000_000}) == pytest.approx(2.5)
    assert usage.cost("claude-opus-5", {"out": 1_000_000}) == pytest.approx(25.0)    # not taken for opus-5-5
    assert usage.cost("some-other-model", {"in": 5}) is None


def test_the_month_adds_up_and_last_month_is_left_out():
    last_month = time.mktime((2026, 11, 30, 12, 0, 0, 0, 0, -1))
    usage.record("claude-opus-5-5", {"input_tokens": 1_000_000}, now=last_month)
    usage.record("claude-opus-5-5", {"input_tokens": 500_000}, now=NOW)
    assert usage.spent("month", NOW) == pytest.approx(2.0)
    out = usage.report(NOW)
    assert "This month: $2.00" in out and "Today: $2.00" in out


def test_unknown_models_are_said_to_be_missing_from_the_total():
    usage.record("claude-future-9", {"input_tokens": 1000}, now=NOW)
    assert "no price" in usage.report(NOW)


def test_the_budget_warns_once_at_80_percent_then_switches_to_the_small_model(monkeypatch):
    from jarvis import brain as B
    from jarvis.core import hub
    said = []
    monkeypatch.setattr(hub, "say", lambda role, text, *a, **k: said.append(text))
    monkeypatch.setenv("JARVIS_MONTHLY_BUDGET", "10")
    b = B.Brain(speak=lambda s: None)
    b._easy = False
    monkeypatch.setattr(usage.time, "time", lambda: NOW)
    usage.record("claude-opus-5-5", {"input_tokens": 2_000_000}, now=NOW)        # $8: 80%
    usage.record("claude-opus-5-5", {"input_tokens": 100_000}, now=NOW)          # $8.40: still 80-100%
    assert len(said) == 1 and "80%" in said[0]
    assert b._model_for() == config.MODEL
    usage.record("claude-opus-5-5", {"input_tokens": 500_000}, now=NOW)          # $10.40
    assert len(said) == 2 and "budget" in said[1]
    assert b._model_for() == config.FAST_MODEL
    assert "Over budget" in usage.report(NOW)


def test_no_budget_means_no_warning_and_no_switch(monkeypatch):
    from jarvis import brain as B
    usage.record("claude-opus-5-5", {"input_tokens": 100_000_000}, now=NOW)
    b = B.Brain(speak=lambda s: None)
    b._easy = False
    assert b._model_for() == config.MODEL and not usage.over_budget(NOW)


def test_each_answer_is_counted(isolated_brain=None):
    """The brain records the usage of every response it gets, under the model that really answered."""
    import asyncio
    from jarvis import brain as B

    class Final:
        stop_reason = "end_turn"
        model = "claude-sonnet-5-5"
        usage = NS(input_tokens=1_000_000, output_tokens=0, cache_read_input_tokens=0, cache_creation_input_tokens=0)
        content = [NS(type="text", text="Hello.")]     # (an empty answer is asked for again)
    b = B.Brain(speak=lambda s: None)

    async def once():
        return Final()
    b._stream_once = once
    b.history = [{"role": "user", "content": "hi"}]
    asyncio.run(b._loop())
    assert usage.spent("month") == pytest.approx(2.0)


def test_an_answer_stopped_part_way_is_still_counted():
    """He says "stop" or the connection drops: the input already sent and the words already written still cost."""
    import asyncio
    from jarvis import brain as B

    class Cut:
        current_message_snapshot = NS(model="claude-sonnet-5-5", usage=NS(
            input_tokens=1_000_000, output_tokens=0, cache_read_input_tokens=0, cache_creation_input_tokens=0))

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def __aiter__(self):
            return self._gen()

        async def _gen(self):
            yield NS(type="text", text="Hello")
            raise ConnectionError("dropped")

    class Client:
        class messages:
            @staticmethod
            def stream(**kw):
                return Cut()
    b = B.Brain(speak=lambda s: None)
    b._get_client = lambda: Client()
    b._fallbacks_on = lambda m: False
    b.history = [{"role": "user", "content": "hi"}]
    with pytest.raises(ConnectionError):
        asyncio.run(b._stream_once())
    assert usage.spent("month") == pytest.approx(2.0)


def test_a_stream_stopped_before_anything_arrived_counts_nothing():
    from jarvis import brain as B

    class Empty:
        @property
        def current_message_snapshot(self):
            raise AssertionError("no message yet")
    B._count_partial(Empty(), "claude-sonnet-5-5")
    assert usage.spent("month") == 0


def test_a_warning_is_not_given_again_after_a_restart(monkeypatch):
    from jarvis.core import hub
    said = []
    monkeypatch.setattr(hub, "say", lambda role, text, *a, **k: said.append(text))
    monkeypatch.setenv("JARVIS_MONTHLY_BUDGET", "10")
    usage.record("claude-opus-5-5", {"input_tokens": 2_000_000}, now=NOW)        # $8: the 80% warning
    monkeypatch.setattr(usage, "_warned", {"month": "", "level": 0})             # Jarvis restarted
    usage.record("claude-opus-5-5", {"input_tokens": 100_000}, now=NOW)
    assert len(said) == 1
    monkeypatch.setenv("JARVIS_MONTHLY_BUDGET", "100")                           # a new budget starts over
    usage.record("claude-opus-5-5", {"input_tokens": 20_000_000}, now=NOW)       # $88.40: past 80% of $100
    assert len(said) == 2 and "$100.00" in said[1]


def test_a_cut_answer_counts_the_words_written_even_before_the_api_reports_them():
    from jarvis import brain as B
    snap = NS(model="claude-sonnet-5-5", content=[NS(type="text", text="x" * 4_000_000)],
              usage=NS(input_tokens=0, output_tokens=1, cache_read_input_tokens=0, cache_creation_input_tokens=0))
    B._count_partial(NS(current_message_snapshot=snap), "claude-sonnet-5-5")
    assert usage.spent("month") == pytest.approx(10.0)          # about a million output tokens at $10


def test_model_names_read_as_versions_in_the_report():
    assert usage._short("claude-haiku-4-5-20251001") == "Haiku 4.5"
    assert usage._short("claude-sonnet-4-6") == "Sonnet 4.6"
    assert usage._short("us.anthropic.claude-opus-5-5") == "Opus 5.5"
    assert usage._short("claude-opus-5") == "Opus 5"
