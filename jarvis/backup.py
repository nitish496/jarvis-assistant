"""Back up and restore what Jarvis knows about you: memory, tasks, reminders, recipes, habits, settings.

`python -m jarvis.backup` (or "Jarvis, back up my data") writes one zip to ~/Documents/Jarvis Backups, readable
only by you. Keys and passwords are never in it: they stay in .env. `python -m jarvis.backup restore <zip>` puts a
backup back, on a new Mac or after a reset; it refuses while Jarvis is running (it would write over the files as you
restore them) and first backs up what is there now, so a restore can itself be undone.
"""
from __future__ import annotations

import fnmatch
import os
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

from jarvis import config

FOLDER = Path.home() / "Documents" / "Jarvis Backups"
# Files that only mean something while Jarvis runs, or are rebuilt: never backed up or restored.
SKIP = {"app.pid", "window.pid", "glow.pid", "glow.on", "brief.stamp", "morning_said.txt", "pointer.json", "tabs.json",
        "timings.jsonl"}
SKIP_DIRS = {"uploads"}                     # files he dropped on the dashboard: his own copies stay where they were
MARK = "jarvis-backup.txt"
APP_COMMAND = ("jarvis.app", "jarvis/app.py")      # what the running Jarvis shows in the process list


def _files(root: Path) -> list[Path]:
    out = []
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if not p.is_file() or p.is_symlink() or rel.parts[0] in SKIP_DIRS or p.name in SKIP or _is_pid_file(p.name) \
                or p.name.endswith((".tmp", ".part")) or p.name.startswith("."):
            continue
        out.append(p)
    return out


def create(dest: Path | None = None) -> Path:
    """Write a backup zip and return its path."""
    from jarvis import __version__
    data = Path(config.DATA_DIR)
    if not data.exists() or not _files(data):
        raise ValueError("There is nothing to back up yet.")
    folder = Path(dest).expanduser() if dest else FOLDER
    if _inside(folder, data):
        raise ValueError("Choose a folder outside Jarvis's data folder: a backup there would hold a copy of itself.")
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / time.strftime("jarvis-backup-%Y%m%d-%H%M%S.zip")
    n = 1
    while out.exists():
        n += 1
        out = folder / time.strftime(f"jarvis-backup-%Y%m%d-%H%M%S-{n}.zip")
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)       # personal: only he can read it
    try:
        with os.fdopen(fd, "wb") as f, zipfile.ZipFile(f, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(MARK, f"Jarvis {__version__} backup, {time.strftime('%Y-%m-%d %H:%M')}\n")
            for p in _files(data):
                z.write(p, p.relative_to(data).as_posix())
    except BaseException:
        out.unlink(missing_ok=True)       # a half-written zip under a backup's name would fail only on restore
        raise
    return out


def _inside(path: Path, folder: Path) -> bool:
    try:
        p, f = Path(path).resolve(), Path(folder).resolve()
    except OSError:
        p, f = Path(path), Path(folder)
    return p == f or f in p.parents


def left_out() -> list[Path]:
    """Memory or settings kept outside the data folder (JARVIS_MEMORY_FILE, JARVIS_SETTINGS_FILE): a backup does not
    hold them, so say so instead of leaving them out silently."""
    data = Path(config.DATA_DIR)
    return [Path(f) for f in (config.MEMORY_FILE, config.SETTINGS_FILE) if Path(f).exists() and not _inside(f, data)]


def left_out_note() -> str:
    gone = left_out()
    return (" Not in it: " + ", ".join(str(f) for f in gone) + " (kept outside the data folder; copy it yourself)."
            if gone else "")


def _is_pid_file(name: str) -> bool:
    return fnmatch.fnmatch(name, "app.*.pid") or name == "app.pid"


def _app_alive(folder: Path | None = None) -> bool:
    """True when a live Jarvis has left its pid file in the data folder (one file per Jarvis, so one on another
    port is seen too)."""
    folder = Path(folder) if folder else Path(config.DATA_DIR)
    for f in sorted(folder.glob("app.*.pid")) + [folder / "app.pid"]:
        try:
            first, _, stored = f.read_text().partition("\n")
            pid = int(first.strip())
        except (OSError, ValueError):
            continue
        if pid == os.getpid():
            continue
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            f.unlink(missing_ok=True)               # left by a Jarvis that died without cleaning up
            continue
        except PermissionError:
            pass
        now = _command_line(pid).strip()
        if not now and not _zombie(pid):
            return True                             # the process is there but its command line could not be read
        if any(x in now for x in APP_COMMAND) or (stored.strip() and now == stored.strip()):
            return True                             # recognised by name, or by the line it recorded for itself
        f.unlink(missing_ok=True)                   # the number now belongs to some other program
    return False


def _zombie(pid: int) -> bool:
    """A process that has ended but is not yet collected: it has no command line and is not running Jarvis."""
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z"
    except (OSError, IndexError):
        pass
    try:
        out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, timeout=5).stdout
        return out.strip().startswith("Z")
    except Exception:
        return False


def _command_line(pid: int) -> str:
    """The process's full command line. ps cuts it to the screen width when it is not printing to a terminal, so a
    long Python path can push the word "jarvis" off the end: read /proc where it exists, and ask ps for full width."""
    try:
        return Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
    except OSError:
        pass
    try:
        return subprocess.run(["ps", "-ww", "-p", str(pid), "-o", "command="], capture_output=True, text=True,
                              timeout=5).stdout
    except Exception:
        return APP_COMMAND[0]           # cannot tell: be careful and treat it as running


def _running() -> str:
    """Why restore must wait: "jarvis" when a Jarvis is running, "port" when only its dashboard port is taken
    (perhaps by another program), "" when nothing is in the way."""
    if _app_alive():
        return "jarvis"
    return "port" if config.port_taken() else ""


class Restored(tuple):
    """(files restored, the backup made of what was there); .removed: files that were not in the backup."""
    removed = 0


def restore(zip_path: Path) -> tuple[int, Path | None]:
    """Put a backup back. Returns (files restored, the backup made of the data that was there before)."""
    zip_path = Path(zip_path).expanduser()
    why = _running()
    if why == "port":
        raise RuntimeError(f"Port {config.PORT} is in use, so Jarvis may be running. Quit Jarvis (menu bar > Quit); "
                           "if it is not running, another program is using that port: close it, then restore.")
    if why:
        raise RuntimeError("Jarvis is running. Quit it first (menu bar > Quit), then restore.")
    with zipfile.ZipFile(zip_path) as z:
        names = z.namelist()
        if MARK not in names:
            raise ValueError("That is not a Jarvis backup.")
        members = []
        for info in z.infolist():
            name = info.filename
            parts = Path(name).parts
            if name == MARK or name.endswith("/") or not parts:
                continue
            if name.startswith("/") or ".." in parts or (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError(f"That backup holds an unsafe entry ({name}); I will not restore it.")   # links, outside
            if parts[0] in SKIP_DIRS or Path(name).name in SKIP or _is_pid_file(Path(name).name):
                continue
            members.append(info)
        if not members:
            raise ValueError("That backup holds no files.")
        data = Path(config.DATA_DIR)
        before = None
        if data.exists() and _files(data):
            before = create(FOLDER)
        data.mkdir(parents=True, exist_ok=True)
        removed = 0
        with tempfile.TemporaryDirectory(dir=data.parent) as tmp:
            try:
                for info in members:
                    z.extract(info, tmp)
            except Exception as e:                  # a damaged zip: nothing has been touched yet
                raise RuntimeError(f"That backup could not be read ({e}). Nothing was changed.") from e
            try:
                for info in members:
                    dst = data / info.filename
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(Path(tmp) / info.filename, dst)
                # The data now is the backup's: what was added since (a recipe, a task) goes, so nothing half-old
                # is left. It is all in the safety backup made above.
                keep = {Path(info.filename).as_posix() for info in members}
                for p in _files(data):
                    if p.relative_to(data).as_posix() not in keep:
                        p.unlink()
                        removed += 1
                for d in sorted((x for x in data.rglob("*") if x.is_dir() and not x.is_symlink()), reverse=True):
                    if d.relative_to(data).parts[0] not in SKIP_DIRS and not any(d.iterdir()):
                        d.rmdir()                   # a folder left empty by the removals
            except Exception as e:
                raise RuntimeError(f"Restore stopped half-way ({e}). The data is part old, part restored; what was "
                                   f"there before is saved in {before or 'nowhere (the folder was empty)'}.") from e
    out = Restored((len(members), before))
    out.removed = removed
    return out


USAGE = ("Usage: python -m jarvis.backup                   back up to the Backups folder\n"
         "       python -m jarvis.backup --to <folder>       back up into that folder\n"
         "       python -m jarvis.backup restore <backup.zip>")


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] in (["-h"], ["--help"]):
        print(USAGE)
        return 0
    # Only these forms: anything else (a typo, an unknown option) would otherwise become a folder full of his data.
    if not (argv == [] or (argv[0] == "restore" and len(argv) == 2) or (argv[0] == "--to" and len(argv) == 2)):
        print(USAGE)
        return 2
    try:
        if argv[0:1] == ["restore"]:
            res = restore(Path(argv[1]))
            n, before = res
            print(f"Restored {n} files." + (f" {res.removed} files that were not in the backup were removed."
                                            if res.removed else "")
                  + (f" What was there before is saved in {before}." if before else ""))
        else:
            print(f"Backed up to {create(Path(argv[1]) if argv else None)}")
            if left_out():
                print(left_out_note().strip())
        return 0
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile) as e:
        print(f"Could not do it: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
