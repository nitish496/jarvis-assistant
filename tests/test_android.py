"""The Android phone tools, with adb replaced by a fake that records what would run on the phone."""
import asyncio
import shlex

import pytest

from jarvis.tools import android
from jarvis.tools.registry import ToolError

SCREEN = ('<?xml version="1.0"?><hierarchy>'
          '<node text="Proceed to pay" bounds="[0,100][200,150]"/>'
          '<node text="Proceed" bounds="[0,300][200,350]"/>'
          '<node text="Proceed to pay later" bounds="[0,500][200,550]"/>'
          '</hierarchy>')


def run(c):
    return asyncio.run(c)


@pytest.fixture
def phone(monkeypatch):
    calls = []
    state = {"screen": SCREEN}

    async def adb(*args, timeout=15.0):
        calls.append(args)
        if args == ("devices",):
            return "List of devices attached\nABC123\tdevice\n"
        if args[-2:] == ("cat", "/sdcard/jarvis_ui.xml"):
            return state["screen"]
        return ""
    monkeypatch.setattr(android, "_adb", adb)
    return calls, state


def _phone_shell(args):
    """What the phone's own shell would run: adb joins the words after 'shell' and the phone's sh splits them."""
    i = args.index("shell")
    return shlex.split(" ".join(args[i + 1:]))


def test_typed_text_reaches_the_phone_as_text_and_is_never_run(phone):
    phone, _ = phone
    msg = "Tom & Jerry; it's $5 (cash) | ok"
    run(android.phone_type(msg))
    typed = [a for a in phone if "input" in a][-1]
    assert _phone_shell(typed) == ["input", "text", msg.replace(" ", "%s")]


def test_a_tap_never_lands_on_a_pay_button_it_was_not_asked_about(phone):
    phone, state = phone
    assert run(android.phone_tap("Proceed")) == "Tapped Proceed on the phone."      # the exact label wins
    assert [a for a in phone if "tap" in a][-1][-2:] == ("100", "325")

    state["screen"] = SCREEN.replace('<node text="Proceed" bounds="[0,300][200,350]"/>', "")
    taps = len([a for a in phone if "tap" in a])
    with pytest.raises(ToolError, match="exact"):
        run(android.phone_tap("Proceed"))
    assert len([a for a in phone if "tap" in a]) == taps
