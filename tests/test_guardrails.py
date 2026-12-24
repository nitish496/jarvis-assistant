"""Guards for the guards: fixed bugs stay fixed.

Every bug found in a past review has a test in one of the files below (see docs/LESSONS.md). Those tests may
grow, but none may be deleted, skipped or marked as an expected failure to make a change pass. The feature
map must keep pointing at files that exist.
"""
import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS = ROOT / "tests"

# How many tests each review file had when it was locked. Raise a number when you add tests; never lower one.
REVIEW_TESTS = {
    "test_review_pass1.py": 19, "test_review_pass2.py": 15, "test_review_pass3.py": 16,
    "test_review_pass4.py": 16, "test_review_pass5.py": 12, "test_review_pass6.py": 12,
    "test_review_pass7.py": 10, "test_review_pass8.py": 10, "test_review_pass9.py": 10,
    "test_review_pass10.py": 9, "test_review_pass11.py": 8, "test_review_pass12.py": 13,
    "test_review_pass13.py": 13, "test_review_pass14.py": 7, "test_review_pass15.py": 12,
    "test_review_pass16.py": 4, "test_review_pass17.py": 7, "test_review_pass18.py": 8,
    "test_review_pass19.py": 8, "test_review_check20.py": 7, "test_gemini_review.py": 5,
}
SKIPS = re.compile(r"mark\.(skip|skipif|xfail)\b|pytest\.(skip|xfail)\(|importorskip")


def _tests_in(path: Path) -> int:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return sum(1 for n in ast.walk(tree)
               if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test"))


def test_no_review_test_was_deleted():
    lost = {}
    for name, locked in REVIEW_TESTS.items():
        path = TESTS / name
        have = _tests_in(path) if path.exists() else 0
        if have < locked:
            lost[name] = f"{have} of {locked}"
    assert not lost, f"review tests were removed (they guard bugs that were fixed once): {lost}"


def test_no_review_test_is_skipped():
    skipped = [name for name in REVIEW_TESTS if SKIPS.search((TESTS / name).read_text(encoding="utf-8"))]
    assert not skipped, f"review tests must run, not be skipped or expected to fail: {skipped}"


def test_new_review_files_are_locked_too():
    found = {p.name for p in TESTS.glob("test_review_*.py")}
    assert found <= set(REVIEW_TESTS), f"add these to REVIEW_TESTS: {sorted(found - set(REVIEW_TESTS))}"


def test_feature_map_points_at_real_files():
    text = (ROOT / "FEATURE_MAP.md").read_text(encoding="utf-8")
    named = set(re.findall(r"`(test_[a-z0-9_]+\.py)`", text))
    named |= set(re.findall(r"`((?:jarvis|scripts|notch)/[^`]*)`", text))
    missing = sorted(n for n in named
                     if not ((TESTS / n).exists() if n.startswith("test_") else (ROOT / n.rstrip("/")).exists()))
    assert not missing, f"FEATURE_MAP.md names files that do not exist: {missing}"
