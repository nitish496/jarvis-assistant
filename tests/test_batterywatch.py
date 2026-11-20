from jarvis.batterywatch import Watch


def test_warns_once_per_level():
    w = Watch()
    assert w.step(50, False) is None
    assert "20 percent" in w.step(20, False)
    assert w.step(19, False) is None
    out = w.step(8, False)
    assert "8 percent" in out and "now" in out
    assert w.step(7, False) is None


def test_ten_line_then_silent():
    w = Watch()
    first = w.step(9, False)
    assert "9 percent" in first and "now" in first
    assert w.step(8, False) is None


def test_charging_rearms():
    w = Watch()
    w.step(15, False)
    assert w.step(15, True) is None
    assert w.step(15, False) is not None


def test_quiet_hours_silent_and_not_consumed():
    w = Watch()
    assert w.step(15, False, quiet=True) is None
    assert w.step(15, False, quiet=False) is not None


def test_no_battery_desktop():
    assert Watch().step(None, True) is None
