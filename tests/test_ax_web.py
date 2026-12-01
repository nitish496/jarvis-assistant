"""The accessibility lookup must degrade to None (never raise) and know web links are clickable."""
from jarvis.tools import ax


def test_clickable_roles_include_web_links_and_buttons():
    assert "AXLink" in ax.CLICKABLE and "AXButton" in ax.CLICKABLE


def test_no_pid_means_no_control():
    assert ax.find_control("Student", None) is None or ax.frontmost_pid() is not None


def test_enable_web_accessibility_is_safe_for_a_bogus_pid():
    ax.ensure_web_accessibility(999999)          # must not raise
    assert 999999 in ax._WEB_ON
