# Instructions for coding agents (and people)

Jarvis is a Python 3.12 voice assistant for macOS. What it does is listed in [FEATURE_MAP.md](FEATURE_MAP.md).

## The one rule

No change may break a part that works, or bring in a new bug. A fix that creates a new bug is not a fix.

## How to fix a bug

1. **Run `scripts/check.sh` first** and keep its last lines: that is the state before your change.
2. **Write a failing test** that shows the bug. Run it and see it fail for the right reason.
3. **Make the smallest fix** that turns the test green. Do not tidy or change other code in the same change.
4. **Run `scripts/check.sh` again.** Everything that passed before must still pass. Never skip, delete or loosen a
   test to get green.
5. **Check [FEATURE_MAP.md](FEATURE_MAP.md)** for every feature the change touches, and run its tests.
6. **Attach proof** to the pull request: the failing test, then the passing test, and the last lines of
   `scripts/check.sh` before and after. For anything you can see (dashboard, notch), add a screenshot.
7. **Get a fresh review.** The change is reviewed by someone, or a new agent session, that did not write it.
   They read the diff and the tests and look for what the fix could break.

## Lessons from past reviews

[docs/LESSONS.md](docs/LESSONS.md) lists every kind of bug the reviews found, the ones that came back after a fix,
and the test that now stops each. Read it before changing the same area.

- A mistake that review comments kept finding becomes a rule in [ruff.toml](ruff.toml), so it is caught by a
  machine on every pull request instead of by a person. Add a rule only once the whole codebase passes it.
- Each past review round has its own test file (`tests/test_review_pass*.py`, `tests/test_review_check20.py`,
  `tests/test_gemini_review.py`). They guard bugs that were already fixed once. `tests/test_guardrails.py` fails if one is deleted or skipped.

## Never commit

`.env` files, API keys, tokens, personal data, or files from your own Jarvis data folder.
`tests/test_no_private_data.py` checks for this.
