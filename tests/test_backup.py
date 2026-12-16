"""Backups: everything he taught Jarvis in one private zip, no keys; restore puts it back safely."""
import json
import os
import stat
import zipfile

import pytest

from jarvis import backup, config


@pytest.fixture
def data(tmp_path, monkeypatch):
    d = tmp_path / "data"
    (d / "recipes").mkdir(parents=True)
    (d / "memory.json").write_text('{"notes": ["He likes tea."]}')
    (d / "tasks.json").write_text("[]")
    (d / "recipes" / "tea.md").write_text("# tea: make tea\n")
    (d / "window.pid").write_text("123")
    (d / "uploads").mkdir()
    (d / "uploads" / "photo.png").write_bytes(b"x")
    monkeypatch.setattr(config, "DATA_DIR", d)
    monkeypatch.setattr(backup, "FOLDER", tmp_path / "backups")
    monkeypatch.setattr(backup, "_running", lambda: False)
    return d


def test_a_backup_holds_what_he_taught_jarvis_and_only_he_can_read_it(data):
    out = backup.create()
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    names = zipfile.ZipFile(out).namelist()
    assert {"memory.json", "tasks.json", "recipes/tea.md", backup.MARK} <= set(names)
    assert "window.pid" not in names and not any(n.startswith("uploads") for n in names)
    assert not any(".env" in n for n in names)


def test_restore_puts_it_back_and_keeps_a_copy_of_what_was_there(data):
    out = backup.create()
    (data / "memory.json").write_text('{"notes": []}')
    (data / "recipes" / "tea.md").unlink()
    n, before = backup.restore(out)
    assert n == 3 and json.loads((data / "memory.json").read_text())["notes"] == ["He likes tea."]
    assert (data / "recipes" / "tea.md").exists()
    assert before and "notes\": []" in zipfile.ZipFile(before).read("memory.json").decode()


def test_restore_refuses_while_jarvis_runs(data, monkeypatch):
    out = backup.create()
    monkeypatch.setattr(backup, "_running", lambda: True)
    with pytest.raises(RuntimeError):
        backup.restore(out)


def test_a_zip_that_is_not_a_backup_or_reaches_outside_is_refused(data, tmp_path):
    plain = tmp_path / "plain.zip"
    with zipfile.ZipFile(plain, "w") as z:
        z.writestr("memory.json", "{}")
    with pytest.raises(ValueError):
        backup.restore(plain)
    evil = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil, "w") as z:
        z.writestr(backup.MARK, "x")
        z.writestr("../../outside.txt", "gotcha")
        z.writestr("/abs.txt", "gotcha")
        z.writestr("memory.json", '{"notes": ["restored"]}')
    n, _ = backup.restore(evil)
    assert n == 1 and not (tmp_path / "outside.txt").exists() and "restored" in (data / "memory.json").read_text()


def test_nothing_to_back_up_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "empty")
    with pytest.raises(ValueError):
        backup.create(tmp_path / "out")
    assert backup.main([str(tmp_path / "out")]) == 1


def test_the_command_line_backs_up_and_restores(data, capsys):
    assert backup.main([]) == 0
    path = capsys.readouterr().out.split("Backed up to ")[1].strip()
    assert backup.main(["restore", path]) == 0 and "Restored" in capsys.readouterr().out
