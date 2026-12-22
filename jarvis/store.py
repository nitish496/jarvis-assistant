"""Read the small JSON files Jarvis keeps, without ever losing one that got damaged.

Jarvis writes these files whole or not at all, but a hand edit, a sync tool or a disk fault can still leave one that
does not parse. Read as "empty", it would be replaced by the next save and everything in it would be gone. So it is
moved aside first (reminders.json -> reminders.json.bad) and he is told where it is.
"""
from __future__ import annotations

import errno
import json
import threading
import time
from pathlib import Path

_lock = threading.Lock()
# The Mac is short of something for a moment: no fault of the file, so it stays where it is and the caller fails.
_NOT_THE_FILE = {errno.EMFILE, errno.ENFILE, errno.ENOMEM, errno.EINTR, errno.EAGAIN}


def load_json(path, kind: type, what: str = ""):
    """The file's contents, a `kind` (list or dict). An empty one when the file is missing, empty or damaged; one
    that is damaged or that macOS will not read is kept beside it as *.bad. what: its name in the message to him ("reminders")."""
    path = Path(path)
    try:
        return _read(path, kind)
    except (FileNotFoundError, NotADirectoryError):
        return kind()                            # not there yet
    except ValueError:
        pass
    except OSError as e:
        if e.errno in _NOT_THE_FILE:
            raise
        time.sleep(0.05)                         # a disk or a sync tool can be busy with it for a moment
    with _lock:                                  # two readers at once: only the first one moves it
        try:
            return _read(path, kind)
        except (FileNotFoundError, NotADirectoryError):
            return kind()
        except ValueError:
            pass
        except OSError as e:
            if e.errno in _NOT_THE_FILE:
                raise
        aside, n = path.with_name(path.name + ".bad"), 1
        while aside.exists():                    # an earlier damaged copy is kept too
            n += 1
            aside = path.with_name(f"{path.name}.bad{n}")
        try:
            path.replace(aside)
        except OSError as e:
            print(f"[store] could not set {path} aside: {e!r}")
            return kind()
    _tell(f"My {what or path.stem} file was damaged and could not be read, so I started a new one. "
          f"The old one is kept as {aside.name} in {aside.parent}.")
    return kind()


def _read(path: Path, kind: type):
    data = path.read_bytes()
    if not data.strip():
        return kind()                            # nothing in it, so nothing to keep
    got = json.loads(data.decode("utf-8-sig"))   # some editors add a mark (BOM); bad UTF-8 is a ValueError too
    if not isinstance(got, kind):
        raise ValueError(f"not a {kind.__name__}")
    return got


def _tell(line: str) -> None:
    """In the activity feed and the chat. The files are read on worker threads too, so it goes by the hub's loop."""
    print(f"[store] {line}")
    try:
        from jarvis.core import hub

        def show() -> None:
            hub.activity(line, "warn")
            hub.say("jarvis", line)
        if hub.loop is None or hub.loop.is_closed():
            show()
        else:
            hub.loop.call_soon_threadsafe(show)
    except Exception as e:  # noqa: BLE001 - telling him must never break the read
        print(f"[store] could not tell him: {e!r}")
