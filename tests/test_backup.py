"""Backups: everything he taught Jarvis in one private zip, no keys; restore puts it back safely."""
import json
import os
import stat
import time
import zipfile
from pathlib import Path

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


def test_restore_gives_back_the_data_as_it_was_not_mixed_with_newer_files(data):
    out = backup.create()
    (data / "recipes" / "coffee.md").write_text("# coffee: added after the backup\n")
    n, before = backup.restore(out)
    assert not (data / "recipes" / "coffee.md").exists()
    assert "recipes/coffee.md" in zipfile.ZipFile(before).namelist()      # kept in the safety copy
    assert (data / "window.pid").exists() and (data / "uploads" / "photo.png").exists()   # never touched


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
    with pytest.raises(ValueError, match="unsafe"):
        backup.restore(evil)
    assert not (tmp_path / "outside.txt").exists() and "He likes tea" in (data / "memory.json").read_text()


def test_a_backup_with_nothing_in_it_does_not_wipe_the_data(data, tmp_path):
    empty = tmp_path / "empty.zip"
    with zipfile.ZipFile(empty, "w") as z:
        z.writestr(backup.MARK, "x")
    with pytest.raises(ValueError, match="no files"):
        backup.restore(empty)
    assert (data / "memory.json").exists() and (data / "recipes" / "tea.md").exists()


def test_nothing_to_back_up_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "empty")
    with pytest.raises(ValueError):
        backup.create(tmp_path / "out")
    assert backup.main(["--to", str(tmp_path / "out")]) == 1


def test_the_command_line_backs_up_and_restores(data, capsys):
    assert backup.main([]) == 0
    path = capsys.readouterr().out.split("Backed up to ")[1].splitlines()[0]      # a second line may name a file kept elsewhere
    assert backup.main(["restore", path]) == 0 and "Restored" in capsys.readouterr().out


def test_restore_sees_jarvis_running_on_another_port(data, monkeypatch):
    """`--port 9999` leaves the default port free; the pid file still tells restore Jarvis is up."""
    import subprocess as sp
    import sys
    monkeypatch.setattr(backup, "APP_COMMAND", ("fake-jarvis-marker",))
    child = sp.Popen([sys.executable, "-c", "import time; time.sleep(30)", "fake-jarvis-marker"])
    try:
        (Path(config.DATA_DIR) / f"app.{child.pid}.pid").write_text(str(child.pid))
        assert backup._app_alive()
        monkeypatch.undo()                       # the real _running, not the fixture's stub
        monkeypatch.setattr(config, "DATA_DIR", data)
        monkeypatch.setattr(backup, "APP_COMMAND", ("fake-jarvis-marker",))
        assert backup._running()
    finally:
        child.kill()
        child.wait()
    assert not backup._app_alive()               # a dead pid is not Jarvis


def test_the_app_marks_itself_running_and_clears_it(tmp_path):
    from jarvis import app
    app._mark_running(tmp_path)
    f = tmp_path / f"app.{os.getpid()}.pid"
    assert f.read_text().splitlines()[0] == str(os.getpid())      # then the command line it was started with
    app._clear_pid()
    assert not f.exists()


def test_a_pid_reused_by_another_program_is_not_jarvis(data, monkeypatch):
    monkeypatch.setattr(backup, "APP_COMMAND", ("fake-jarvis-marker",))
    import subprocess as sp
    import sys
    child = sp.Popen([sys.executable, "-c", "import time; time.sleep(30)", "jarvis_tests_only"])
    try:
        # Popen returns while the child is still starting its program, and for a moment the system shows no command
        # line for it. The check rightly calls such a process "maybe Jarvis", so wait until it has one.
        end = time.time() + 5
        while "jarvis_tests_only" not in backup._command_line(child.pid) and time.time() < end:
            time.sleep(0.01)
        (Path(config.DATA_DIR) / f"app.{child.pid}.pid").write_text(str(child.pid))
        assert not backup._app_alive()
    finally:
        child.kill()
        child.wait()


def test_shutdown_removes_the_pid_file(tmp_path):
    from jarvis import app
    app._mark_running(tmp_path)
    app._clear_pid()
    assert not list(tmp_path.glob("app.*.pid"))


def test_a_long_python_path_does_not_hide_jarvis(monkeypatch):
    """ps cuts the command line at 80 columns when piped; the check must still see the word jarvis."""
    calls = []

    def fake_run(args, **kw):
        calls.append(args)
        class R:
            stdout = "/" + "x" * 90 + "/python -m jarvis.app"
        return R()
    monkeypatch.setattr(backup.subprocess, "run", fake_run)
    monkeypatch.setattr(backup.Path, "read_bytes", lambda self: (_ for _ in ()).throw(OSError()))
    assert "jarvis" in backup._command_line(12345)
    assert "-ww" in calls[0]


def test_two_jarvises_each_keep_their_own_pid_file(tmp_path, monkeypatch):
    """A on the default port, B on --port 9999: B quitting must not hide A, and A quitting must not hide B."""
    import subprocess as sp
    import sys
    from jarvis import app
    monkeypatch.setattr(backup, "APP_COMMAND", ("fake-jarvis-marker",))
    first = sp.Popen([sys.executable, "-c", "import time; time.sleep(30)", "fake-jarvis-marker"])
    try:
        (tmp_path / f"app.{first.pid}.pid").write_text(str(first.pid))
        app._mark_running(tmp_path)               # the second Jarvis
        app._clear_pid()                          # ... quits
        assert backup._app_alive(tmp_path)        # the first is still seen
    finally:
        first.kill()
        first.wait()
    assert not backup._app_alive(tmp_path)


def test_pid_files_are_never_backed_up(data):
    (data / "app.4242.pid").write_text("4242")
    import zipfile as zf
    assert not any("app." in n and n.endswith(".pid") for n in zf.ZipFile(backup.create()).namelist())


def test_when_the_process_list_cannot_be_read_jarvis_counts_as_running(monkeypatch):
    def broken(*a, **k):
        raise OSError("no ps")
    monkeypatch.setattr(backup.subprocess, "run", broken)
    monkeypatch.setattr(backup.Path, "read_bytes", lambda self: (_ for _ in ()).throw(OSError()))
    assert any(x in backup._command_line(12345) for x in backup.APP_COMMAND)


def test_the_pid_file_goes_last_in_shutdown():
    import inspect
    from jarvis import app
    src = inspect.getsource(app.JarvisApp._shutdown)
    assert src.index("stop_server") < src.index("_clear_pid()") < src.index("self.stopped.set()")


def test_a_file_name_with_a_backslash_is_backed_up_and_restored_like_any_other(data):
    odd = data / "recipes" / "a\\b.md"
    odd.write_text("# odd name\n")
    out = backup.create()
    assert "recipes/a\\b.md" in zipfile.ZipFile(out).namelist()
    odd.unlink()
    backup.restore(out)
    assert odd.exists()


def test_an_entry_with_no_name_is_skipped_not_a_crash(data, tmp_path):
    z = tmp_path / "x.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr(backup.MARK, "x")
        f.writestr("memory.json", "{}")
        f.writestr(zipfile.ZipInfo("."), "")
    assert backup.restore(z)[0] == 1


def test_a_restore_that_fails_half_way_says_where_the_old_data_is(data, monkeypatch):
    out = backup.create()
    (data / "extra.json").write_text("{}")
    real = Path.unlink

    def boom(self, *a, **k):
        if self.name == "extra.json":
            raise PermissionError("locked")
        return real(self, *a, **k)
    monkeypatch.setattr(Path, "unlink", boom)
    with pytest.raises(RuntimeError, match="saved in .*jarvis-backup"):
        backup.restore(out)


def test_jarvis_is_found_by_the_command_line_it_recorded_even_with_another_launcher(tmp_path, monkeypatch):
    import subprocess as sp
    import sys
    child = sp.Popen([sys.executable, "-c", "import time; print('up', flush=True); time.sleep(30)",
                      "some-other-launcher"], stdout=sp.PIPE, text=True)
    try:
        child.stdout.readline()          # wait until the child is really running, so its command line is final
        line = backup._command_line(child.pid).strip()
        (tmp_path / f"app.{child.pid}.pid").write_text(f"{child.pid}\n{line}")
        assert backup._app_alive(tmp_path)               # no 'jarvis.app' in it, but it said it was Jarvis
        assert (tmp_path / f"app.{child.pid}.pid").exists()
    finally:
        child.kill()
        child.wait()
        child.stdout.close()


def test_starting_sweeps_the_pid_files_of_jarvises_that_died(tmp_path):
    from jarvis import app
    (tmp_path / "app.999999.pid").write_text("999999")
    app._mark_running(tmp_path)
    app._clear_pid()
    assert not list(tmp_path.glob("app.*.pid"))


def test_stale_pid_files_are_removed(tmp_path):
    f = tmp_path / "app.999999.pid"
    f.write_text("999999")                                   # no such process
    assert not backup._app_alive(tmp_path)
    assert not f.exists()


def test_restore_tells_how_many_files_it_removed(data, capsys):
    out = backup.create()
    (data / "newer-feature.json").write_text("{}")
    assert backup.main(["restore", str(out)]) == 0
    assert "1 files that were not in the backup were removed" in capsys.readouterr().out


def test_restore_removes_folders_it_left_empty(data):
    out = backup.create()
    (data / "extras").mkdir()
    (data / "extras" / "x.json").write_text("{}")
    backup.restore(out)
    assert not (data / "extras").exists()
    assert (data / "uploads").exists()                      # his own dropped files stay where they were


def test_an_unreadable_command_line_counts_as_running_and_keeps_the_file(tmp_path, monkeypatch):
    import subprocess as sp
    import sys
    child = sp.Popen([sys.executable, "-c", "import time; time.sleep(30)", "x"])
    try:
        f = tmp_path / f"app.{child.pid}.pid"
        f.write_text(str(child.pid))
        monkeypatch.setattr(backup, "_command_line", lambda pid: "")
        assert backup._app_alive(tmp_path) and f.exists()
    finally:
        child.kill()
        child.wait()


def test_a_damaged_zip_says_nothing_was_changed(data, tmp_path):
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w", zipfile.ZIP_STORED) as z:
        z.writestr(backup.MARK, "x")
        z.writestr("memory.json", '{"notes": ["from the zip"]}')
    raw = bytearray(bad.read_bytes())
    k = raw.find(b"from the zip")                          # inside the stored member: its checksum no longer matches
    raw[k:k + 4] = b"XXXX"
    bad.write_bytes(bytes(raw))
    before_text = (data / "memory.json").read_text()
    with pytest.raises(RuntimeError, match="Nothing was changed"):
        backup.restore(bad)
    assert (data / "memory.json").read_text() == before_text


def test_a_zombie_with_no_command_line_does_not_block_a_restore(tmp_path, monkeypatch):
    import subprocess as sp
    import sys
    child = sp.Popen([sys.executable, "-c", "import time; time.sleep(30)", "x"])
    try:
        f = tmp_path / f"app.{child.pid}.pid"
        f.write_text(str(child.pid))
        monkeypatch.setattr(backup, "_command_line", lambda pid: "")
        monkeypatch.setattr(backup, "_zombie", lambda pid: True)
        assert not backup._app_alive(tmp_path)
        assert not f.exists()
    finally:
        child.kill()
        child.wait()


@pytest.mark.parametrize("args", [["--help"], ["-h"], ["restor", "x.zip"], ["somefolder"], ["restore"],
                                  ["--to"], ["restore", "a.zip", "b"]])
def test_only_the_known_command_forms_are_accepted(data, tmp_path, monkeypatch, capsys, args):
    """A typo or --help must never turn into a folder of his data in whatever folder he is in."""
    here = tmp_path / "here"
    here.mkdir()
    monkeypatch.chdir(here)
    assert backup.main(args) in (0, 2)
    assert "Usage" in capsys.readouterr().out
    assert list(here.iterdir()) == [] and not (tmp_path / "backups").exists()


def test_backing_up_into_a_chosen_folder(data, tmp_path, capsys):
    assert backup.main(["--to", str(tmp_path / "mine")]) == 0
    assert list((tmp_path / "mine").glob("*.zip"))


def test_a_taken_port_is_named_instead_of_blaming_jarvis(data, monkeypatch):
    out = backup.create()
    monkeypatch.setattr(backup, "_running", lambda: "port")
    with pytest.raises(RuntimeError, match=f"Port {config.PORT} is in use"):
        backup.restore(out)


def test_a_backup_that_fails_part_way_leaves_no_broken_zip(data, tmp_path, monkeypatch):
    out = tmp_path / "out"

    def full(self, *a, **k):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(zipfile.ZipFile, "write", full)
    with pytest.raises(OSError):
        backup.create(out)
    assert list(out.glob("*.zip")) == []


def test_the_port_reads_free_right_after_jarvis_closed_it_but_taken_while_it_listens():
    import socket
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    port = srv.getsockname()[1]
    srv.listen()
    assert config.port_taken("127.0.0.1", port)
    cli = socket.create_connection(("127.0.0.1", port))
    conn, _ = srv.accept()
    conn.close()                    # the server side closes first: its end lingers in TIME_WAIT
    srv.close()
    cli.close()
    assert not config.port_taken("127.0.0.1", port)


def test_a_backup_is_not_written_inside_the_data_folder(data):
    with pytest.raises(ValueError, match="outside"):
        backup.create(config.DATA_DIR / "sub")
    assert backup.main(["--to", str(config.DATA_DIR)]) == 1


def test_memory_kept_outside_the_data_folder_is_named_as_left_out(data, tmp_path, monkeypatch, capsys):
    outside = tmp_path / "elsewhere-memory.json"
    outside.write_text("{}")
    monkeypatch.setattr(config, "MEMORY_FILE", outside)
    monkeypatch.setattr(config, "SETTINGS_FILE", config.DATA_DIR / "settings.json")
    assert backup.left_out() == [outside]
    assert backup.main(["--to", str(tmp_path / "out")]) == 0
    assert "Not in it: " + str(outside) in capsys.readouterr().out
