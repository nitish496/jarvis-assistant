"""The offline (local) brain only sees a few tools per request, picked by words. The newer tools must be among them."""
import pytest

from jarvis import tools  # noqa: F401  registers everything
from jarvis.ollama_brain import pick_tools
from jarvis.tools import registry

CASES = {
    "good night": "good_night",
    "plan my day": "plan_my_day",
    "what should i do today": "plan_my_day",
    "snooze that for ten minutes": "snooze_reminder",
    "start a pomodoro": "start_pomodoro",
    "focus for an hour": "set_focus",
    "i am studying, do not disturb": "set_focus",
    "make a study plan for physics exam on the twentieth": "study_plan",
    "remind me every day at seven thirty to take vitamins": "add_repeating_reminder",
    "what did you do for me this week": "week_recap",
    "use the charon voice": "set_voice",
    "make the glow green": "set_colour",
}


@pytest.mark.parametrize("phrase,tool", list(CASES.items()))
def test_local_brain_is_offered_the_right_tool(phrase, tool):
    all_tools = [{"name": t.name, "description": t.description} for t in registry.REGISTRY.values()]
    assert tool in [t["name"] for t in pick_tools(phrase, all_tools)]


TELUGU = {
    "నా మెయిల్స్ చూడు": "check_mail",
    "ఇప్పుడు టైమ్ ఎంత": "get_time",
    "బ్యాటరీ ఎంత ఉంది": "system_stats",
    "రేపు ఉదయం రిమైండర్ పెట్టు": "add_reminder",
    "గుడ్ నైట్": "good_night",
    "నేను చదువుతున్నాను డిస్టర్బ్ చేయకు": "set_focus",
    "10 నిమిషాల టైమర్ పెట్టు": "set_timer",
    "आज का मौसम बताओ": "weather",
}


@pytest.mark.parametrize("phrase,tool", list(TELUGU.items()))
def test_local_brain_understands_telugu_and_hindi_words(phrase, tool):
    all_tools = [{"name": t.name, "description": t.description} for t in registry.REGISTRY.values()]
    assert tool in {t["name"] for t in all_tools}
    assert tool in [t["name"] for t in pick_tools(phrase, all_tools)]


def test_local_brain_is_offered_cancel_reminder():
    all_tools = [{"name": t.name, "description": t.description} for t in registry.REGISTRY.values()]
    assert "cancel_reminder" in [t["name"] for t in pick_tools("cancel that reminder about the mail", all_tools)]


def test_local_brain_is_offered_whats_coming():
    all_tools = [{"name": t.name, "description": t.description} for t in registry.REGISTRY.values()]
    assert "whats_coming" in [t["name"] for t in pick_tools("what is coming up this week", all_tools)]
