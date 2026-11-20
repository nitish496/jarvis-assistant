import asyncio

import pytest

from jarvis import chatguard


@pytest.mark.parametrize("text", [
    "I have a physics exam tomorrow and I feel nervous",
    "I am so tired today", "i'm really stressed about the deadline", "thanks a lot", "Thank you Jarvis",
    "that was awesome", "I feel lonely tonight", "feeling a bit anxious",
    "కొంచెం భయంగా ఉంది రేపు ఎగ్జామ్", "నాకు చాలా బోర్ గా ఉంది", "मुझे बहुत घबराहट हो रही है", "धन्यवाद",
])
def test_feelings_and_thanks_are_chat(text):
    assert chatguard.is_chat(text)


@pytest.mark.parametrize("text", [
    "I am tired, remind me to sleep at ten",
    "I feel like listening to some music",
    "I am nervous, what is on my calendar tomorrow",
    "I feel nervous. Can you plan my revision?",
    "thanks, now open Safari",
    "I am bored, tell me a joke",
    "am I tired?",
    "how do I feel better",
    "set a timer I am nervous",
    "plan my day",
    "what time is it",
    "I have an exam tomorrow",                      # no feeling word: the model may look at the calendar
    "", "   ",
    "I feel " + "very " * 30 + "tired",             # long: probably more than a remark
    "నాకు రేపు ఎగ్జామ్ ఉంది రిమైండర్ పెట్టు, భయంగా ఉంది",
])
def test_requests_questions_and_topics_are_not_chat(text):
    assert not chatguard.is_chat(text)


def test_brain_gives_no_tools_to_chat_and_all_tools_to_requests():
    from jarvis import tools  # noqa: F401
    from jarvis.brain import Brain
    b = Brain(client=object(), speak=lambda t: None)

    async def stop(*a, **k):
        raise asyncio.CancelledError()
    b._loop = stop
    for text, expect_tools in (("I feel nervous about tomorrow", False), ("remind me to call mom", True)):
        try:
            asyncio.run(b._chat(text))
        except asyncio.CancelledError:
            pass
        assert bool(b._params()) is expect_tools, text


def test_chat_turn_tells_the_model_it_has_no_tools_and_must_not_claim_actions():
    from jarvis.brain import Brain
    b = Brain(client=object(), speak=lambda t: None)
    b._chat_only = True
    assert "no tools this turn" in b._system() and "never say" in b._system()
    b._chat_only = False
    assert "no tools this turn" not in b._system()
