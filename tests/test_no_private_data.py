"""Nothing private goes into the repository: no real keys, personal mail addresses, home-folder paths or phone
numbers in any tracked file. Words of your own (your name, city, college) can be listed one per line in
.private-words at the top of the project: that file is never committed, and this check refuses them too."""
import re
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
KEYS = re.compile(r"sk-ant-(?:api|admin)\d\d-[A-Za-z0-9_-]{20,}|AIza[0-9A-Za-z_-]{35}|gsk_[A-Za-z0-9]{40,}"
                  r"|gh[pousr]_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{40,}|xox[abpr]-[A-Za-z0-9-]{20,}"
                  r"|nvapi-[A-Za-z0-9_-]{40,}|sk-or-v1-[a-f0-9]{40,}|csk-[a-z0-9]{40,}|AKIA[0-9A-Z]{16}"
                  r"|-----BEGIN (?:RSA |EC |OPENSSH |)PRIVATE KEY-----")
EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+\.)+[A-Za-z]{2,}\b")
# Placeholder addresses used in tests and docs.
OK_MAIL = re.compile(r"@(?:[a-z0-9-]+\.)*(?:example\.(?:com|edu|org)|users\.noreply\.github\.com|anthropic\.com|"
                     r"s\.whatsapp\.net|g\.us|shop\.com|uni\.edu|other\.edu|college\.edu|v\.edu|b\.com|y\.com|b\.c|"
                     r"accounts\.google\.com|mail\.crunchyroll\.com|internshala\.com)$|^(?:me|you|a|x|name)@", re.I)
HOME_PATH = re.compile(r"/Users/(?!x\b|you\b|Shared\b|\$|<)[A-Za-z0-9._-]+")
PHONE = re.compile(r"(?<![\w.])\+?91[ -]?[6-9]\d{4}[ -]?\d{5}(?!\d)")
DUMMY_PHONES = {"919876543210", "+919876543210", "9876543210"}


def _real_phone(text: str) -> bool:
    digits = re.sub(r"\D", "", text)[-10:]
    return digits not in DUMMY_PHONES and len(set(digits)) > 3      # 90000 00000, 98888 77777: placeholders


def _in_git() -> bool:
    return subprocess.run(["git", "rev-parse", "--git-dir"], cwd=REPO, capture_output=True).returncode == 0


def _tracked() -> list[Path]:
    if not _in_git():
        pytest.skip("not a git checkout (an unpacked release): nothing to list")
    out = subprocess.run(["git", "ls-files", "-z"], cwd=REPO, capture_output=True, check=True).stdout
    return [REPO / n for n in out.decode().split("\0") if n]


def _texts():
    for p in _tracked():
        if not p.is_file() or p.suffix in (".wav", ".gif", ".mp4", ".png", ".jpg", ".onnx", ".bin"):
            continue
        try:
            yield p, p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue


def test_no_real_keys_are_committed():
    hits = [f"{p.relative_to(REPO)}: {m.group(0)[:12]}..." for p, t in _texts() for m in KEYS.finditer(t)]
    assert not hits, hits


def test_no_personal_mail_addresses_are_committed():
    hits = sorted({f"{p.relative_to(REPO)}: {m.group(0)}" for p, t in _texts() for m in EMAIL.finditer(t)
                   if not OK_MAIL.search(m.group(0))})
    assert not hits, hits


def test_no_home_folder_paths_or_phone_numbers_are_committed():
    hits = [f"{p.relative_to(REPO)}: {m.group(0)}" for p, t in _texts()
            for m in list(HOME_PATH.finditer(t)) + [x for x in PHONE.finditer(t)
                                                     if _real_phone(x.group(0))]]
    assert not hits, hits


def test_private_words_listed_locally_are_not_committed():
    words_file = REPO / ".private-words"
    if not words_file.exists():
        pytest.skip("no .private-words file on this machine")
    words = [w.strip().lower() for w in words_file.read_text(encoding="utf-8").splitlines()
             if w.strip() and not w.startswith("#")]
    hits = [f"{p.relative_to(REPO)}: {w}" for p, t in _texts() for w in words if w in t.lower()]
    assert not hits, hits


def test_the_private_words_file_itself_is_never_committed():
    if not _in_git():
        pytest.skip("not a git checkout")
    assert subprocess.run(["git", "check-ignore", "-q", ".private-words"], cwd=REPO).returncode == 0
