"""File tools. Deleting always asks first. Shell commands ask only when they look risky."""
from __future__ import annotations

import asyncio
import os
import re
import shutil
import unicodedata
from pathlib import Path

from jarvis import names
from jarvis.tools import registry
from jarvis.tools.registry import Tool, ToolError, aq, register, schema

HOME = Path.home()
BLOCKED = ["rm -rf /", "rm -rf ~", "rm -rf $home", "rm -fr /", "rm -fr ~", "sudo ", "mkfs",
           "diskutil erase", "diskutil partition", "dd if=", "dd of=", ":(){", "> /dev/disk",
           "csrutil", "nvram ", "chmod -r 000", "shutdown", "halt"]
_RM_RF = re.compile(r"\brm\s+(?:-\w+\s+)*-\w*(?:rf|fr)\w*|\brm\s+(?:-\w+\s+)*-r\s+(?:-\w+\s+)*-f|\bsudo\b")
PROTECTED = {"/", "/Users", "/System", "/Library", "/Applications", "/private", "/usr", "/bin", "/etc", "/var",
             str(HOME), str(HOME / "Desktop"), str(HOME / "Documents"), str(HOME / "Downloads"),
             str(HOME / "Library"), str(HOME / "Movies"), str(HOME / "Music"), str(HOME / "Pictures")}


SECRET_DIRS = [HOME / ".ssh", HOME / ".aws", HOME / ".gnupg", HOME / ".config" / "gcloud", HOME / "Library" / "Keychains",
               HOME / ".docker", HOME / ".kube", HOME / ".npmrc", HOME / ".netrc"]


# Single files that hold keys or logins, wherever they are: API keys in .env files (Jarvis's own too), the GitHub
# and package-registry tokens, private keys and certificates.
SECRET_FILE = re.compile(r"^(\.env(\..*)?|\.git-credentials|\.pypirc|\.pgpass|\.npmrc|\.netrc|credentials(\.json)?|"
                         r"id_(rsa|dsa|ecdsa|ed25519)(\.pub)?|.*\.(pem|p12|pfx|keychain-db|kdbx))$", re.I)
SECRET_DIRS += [HOME / ".config" / "gh", HOME / ".config" / "anthropic", HOME / ".claude", HOME / ".azure",
                HOME / ".password-store"]
_EXAMPLE = re.compile(r"\.(example|sample|template)$", re.I)


def _fold(path) -> str:
    """A name or path as the Mac's disk compares it: capitals, the two ways to store an accented letter and invisible
    characters make no difference there, so ~/library/launchagents IS ~/Library/LaunchAgents. Every rule below that
    looks at names compares them this way (on a disk that does tell them apart, it only refuses a little more)."""
    s = "".join(c for c in str(path) if unicodedata.category(c) != "Cf")
    return unicodedata.normalize("NFD", unicodedata.normalize("NFD", s).casefold())


def _under(real: Path, folder) -> bool:
    """real is that folder or something in it, by the disk's own rules for names."""
    r, f = _fold(real), _fold(folder)
    return r == f or r.startswith(f.rstrip("/") + "/")


def _parts(real: Path) -> tuple[str, ...]:
    """The folders below his home folder, folded."""
    return tuple(_fold(x) for x in real.relative_to(HOME).parts)


def _secret_name(name: str) -> bool:
    n = _fold(name)
    return bool(SECRET_FILE.match(n)) and not _EXAMPLE.search(n)


def _p(path: str, write: bool = False) -> Path:
    """The path he named, checked: file tools stay inside his home folder and never touch secrets (SSH keys,
    cloud logins, Keychain, files of API keys). write=True (creating, moving into): never into ~/Library (but for
    the synced iCloud and cloud-drive folders in it) or a
    hidden file or folder, where a new file runs code at the next login (LaunchAgents, .zshrc) or changes how
    apps behave. Anything else is refused with a plain reason."""
    p = Path(os.path.expanduser(path)).expanduser()
    try:
        real = p.resolve()
    except Exception:
        real = p
    if not (real == HOME or HOME in real.parents):
        raise ToolError("That is outside your home folder. I only work inside it.")
    for s in SECRET_DIRS:
        if _under(real, s):
            raise ToolError("That holds secrets (keys or logins), so I will not touch it.")
    if _secret_name(real.name):
        raise ToolError("That file holds secrets (keys or logins), so I will not touch it.")
    if write:
        parts = _parts(real)
        synced = parts[:2] in (("library", "mobile documents"), ("library", "cloudstorage"))   # iCloud, Drive...
        if parts and ((parts[0] == "library" and not synced) or any(x.startswith(".") for x in parts)):
            raise ToolError("I do not create or move files into Library or hidden folders: a file there can run "
                            "code or change how apps behave. Do that one yourself.")
    return p


def _inside(real: Path, folder: Path) -> bool:
    try:
        f = folder.resolve()
    except Exception:
        f = folder
    return _under(real, f)


def _private(real: Path) -> bool:
    """In a hidden or Library folder of his home, where apps keep keys, logins and history, and not one of the places
    there for files he means to show (files dropped on the dashboard, Messages attachments, iCloud and other synced
    drives)."""
    if not (real == HOME or HOME in real.parents):
        return False
    parts = _parts(real)
    if not (any(x.startswith(".") for x in parts) or parts[:1] == ("library",)):
        return False
    from jarvis import config
    open_ok = [Path(config.DATA_DIR) / "uploads", HOME / "Library" / "Messages" / "Attachments",
               HOME / "Library" / "Mobile Documents", HOME / "Library" / "CloudStorage"]
    return not any(_inside(real, d) for d in open_ok)


def _view_path(path: str) -> Path:
    """A file to look at (and upload to Gemini to describe): anything in his home folder that _p allows, and also
    files on external drives and in the temporary folders, where attached and dragged-in files often are. Files of
    keys or logins are refused wherever they are; system folders are not looked into."""
    import tempfile
    p = Path(os.path.expanduser(path))
    try:
        real = p.resolve()
    except Exception:
        real = p
    if real == HOME or HOME in real.parents:
        _p(path)
        # Hidden folders and Library hold app logins and keys beyond the known list (a session file, cookies): what
        # is looked at goes to Gemini, so they are not looked into (see _private).
        if _private(real):
            raise ToolError("That is in a hidden or Library folder, where apps keep keys and logins, so I will "
                            "not look at it. Copy it to your Desktop if you want me to.")
        return real                       # open what was checked: a link swapped in afterwards is not followed
    roots = [Path("/Volumes"), Path(tempfile.gettempdir()).resolve(), Path("/tmp").resolve()]    # his own temp only
    if not any(r in real.parents for r in roots):
        raise ToolError("That is outside your home folder. I only look at files there, on external drives or "
                        "attached ones.")
    if _secret_name(real.name):
        raise ToolError("That file holds secrets (keys or logins), so I will not touch it.")
    # A backup disk or another Mac's disk holds a whole home folder: its hidden folders (.ssh, .config/gh,
    # .password-store ...) and Library (Keychains) hold keys and logins, so they are not looked into either.
    if any(x.startswith(".") or x == "library" for x in map(_fold, real.parts[1:])):
        raise ToolError("That is in a hidden or Library folder, where keys and logins are kept, so I will not "
                        "look at it.")
    return real


def _is_protected(p: Path) -> bool:
    try:
        r = str(p.resolve())
    except Exception:
        r = str(p)
    return bool({_fold(r), _fold(p), _fold(r).rstrip("/")} & {_fold(x) for x in PROTECTED})


def is_blocked_command(cmd: str) -> bool:
    low = " ".join(cmd.lower().split())
    return any(b in low for b in BLOCKED) or bool(_RM_RF.search(low))


# Commands that change, remove, install, send or run other code: these ask first. Everything
# else (looking, listing, opening, reading) just runs and is logged. Not a security boundary:
# the hard blocks above stay, and the user sees every command in the activity feed.
_RISKY = re.compile(
    r"\b(rm|rmdir|unlink|srm|shred|mv|dd|kill|killall|pkill|reboot|launchctl|chmod|chown|chflags|ln|"
    r"brew|pip|pip3|npm|npx|pnpm|yarn|uv|gem|cargo|port|mas|softwareupdate|installer|hdiutil|"
    r"ssh|scp|sftp|rsync|nc|ftp|crontab|tee|truncate|pmset|networksetup|scutil|security|tccutil|"
    r"python|python3|node|ruby|perl|php|bash|sh|zsh|eval|exec|source|xargs|mail|sendmail|trash|empty)\b"
    r"|\bdefaults\s+(write|delete)\b|\bgit\s+(push|reset|clean|checkout|rebase|commit|merge|pull)\b"
    r"|\bsed\s+-i|\bfind\b.*-(delete|exec)|\b(curl|wget)\b.*(\||-o\b|-O\b|--output|-d\b|--data|-X\b|-F\b|-T\b)"
    r"|\bosascript\b.*\b(delete|send|empty|erase|remove|move|shell script|password|keychain|purchase|buy|pay|quit|restart|shut)"
    r"|\bopen\b.*\.(command|sh|pkg|dmg|app/contents)", re.I | re.S)
_REDIRECT = re.compile(r"(?<![0-9&])>>?(?!\s*/dev/null|&)")


def is_risky_command(cmd: str) -> bool:
    low = " ".join(str(cmd).lower().split())
    return bool(_RISKY.search(low) or _REDIRECT.search(low.replace("2>&1", "").replace("2>/dev/null", "")))


async def list_folder(path: str = "~") -> str:
    p = _p(path)
    if not p.is_dir():
        raise ToolError(f"{path} is not a folder.")
    try:
        names = sorted(os.listdir(p), key=str.lower)
    except OSError as e:
        raise ToolError(str(e))
    names = [n for n in names if not n.startswith(".")]
    shown = [n + ("/" if (p / n).is_dir() else "") for n in names[:100]]
    more = f" (and {len(names) - 100} more)" if len(names) > 100 else ""
    return (", ".join(shown) or "Empty folder.") + more


def _reads_private(inp: dict) -> bool:
    """Reading asks first for a hidden or Library file: shell settings, history and app logins are there, and what
    is read goes to the model. (A file that is refused outright is not asked about.)"""
    try:
        return _private(_p(str(inp.get("path", ""))).resolve())
    except ToolError:
        return False


async def read_text_file(path: str) -> str:
    p = _p(path)
    if _private(p.resolve()) and not registry.gate().get("approved"):
        raise ToolError("That is a hidden or Library file, where keys and logins are kept, so I only read it after "
                        "you say yes.")
    if not p.is_file():
        raise ToolError(f"{path} is not a file.")
    def _head() -> bytes:
        with open(p, "rb") as f:
            return f.read(20000)
    try:
        data = await asyncio.to_thread(_head)
    except OSError as e:
        raise ToolError(str(e))
    if b"\0" in data:
        raise ToolError("That looks like a binary file, not text.")
    text = data.decode("utf-8", "replace")
    return text[:2000] + ("\n[truncated]" if len(text) > 2000 or p.stat().st_size > 20000 else "")


async def find_files(name: str, folder: str = "") -> str:
    args = ["mdfind"] + (["-onlyin", str(_p(folder))] if folder else []) + ["-name", name]
    code, out = await registry.sh(args, timeout=15)
    if code != 0:
        raise ToolError(f"Search failed: {out}")
    lines = [ln for ln in out.splitlines() if ln.startswith("/")][:20]      # nothing found: only mdfind's own log lines
    return "\n".join(lines) or "No files found."


async def create_folder(path: str) -> str:
    p = _p(path, write=True)
    if p.exists():
        raise ToolError(f"{path} already exists.")
    try:
        p.mkdir(parents=True)
    except OSError as e:
        raise ToolError(str(e))
    return f"Created folder {p}."


async def write_text_file(path: str, content: str) -> str:
    p = _p(path, write=True)
    if p.exists():
        raise ToolError(f"{path} already exists. I only create new files.")
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    except OSError as e:
        raise ToolError(str(e))
    return f"Created {p}."


async def move_to_trash(path: str) -> str:
    p = _p(path)
    if _is_protected(p):
        raise ToolError(f"{path} is a protected folder and cannot be deleted.")
    if not p.exists():
        raise ToolError(f"{path} does not exist.")
    target = p.resolve()
    if p.is_symlink():                       # an alias goes itself, not the folder or file it points to
        _p(str(p.parent))
        target = p.parent.resolve() / p.name
    code, out = await registry.osa(f'tell application "Finder" to delete POSIX file {aq(str(target))}', timeout=20)
    if code != 0:
        raise ToolError(f"Could not move it to the Trash: {out}")
    return f"Moved {p.name} to the Trash. It can be put back from there."


async def move_or_rename(source: str, destination: str) -> str:
    s, d = _p(source), _p(destination, write=True)
    if not s.exists():
        raise ToolError(f"{source} does not exist.")
    if _is_protected(s):
        raise ToolError(f"{source} is a protected folder and cannot be moved.")
    # "foo.txt" to "Foo.txt": on the Mac's disk that name is already there, but it is this same file.
    recased = s.name != d.name and _fold(s.name) == _fold(d.name) and d.exists() and os.path.samefile(s, d)
    into = not recased and (d.is_dir() or destination.endswith("/"))       # "~/Archive/": a folder, made if missing
    if into:
        folder, d = d, _p(str(d / s.name), write=True)     # the name it lands under is checked too (~/.zshrc)
    # Moving a private folder out would take its logins to where no rule covers them, and breaks the app it belongs
    # to. A link moves as itself, so only where the link is counts.
    if _private(s.parent.resolve() / s.name if s.is_symlink() else s.resolve()):
        raise ToolError("I do not move things out of hidden or Library folders: apps keep their settings and logins "
                        "there. Do that one yourself.")
    if into:
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            raise ToolError(str(e))
    if d.exists() and not recased:
        raise ToolError(f"{d} already exists. I will not overwrite it.")
    try:
        shutil.move(str(s), str(d))
    except OSError as e:
        raise ToolError(str(e))
    return f"Moved {s.name} to {d}."


async def run_command(command: str) -> str:
    if is_blocked_command(command):
        raise ToolError("That command is blocked for safety.")
    code, out = await registry.zsh(command, timeout=60)
    out = out[:3000]
    if code == 124:
        raise ToolError("The command took too long and was stopped.")
    return out if code == 0 else f"Exit code {code}. {out}"


P = {"type": "string"}
register(Tool("list_folder", "List files in a folder.", schema({"path": P}), "Files", 1, list_folder,
              lambda i: f"Listed {i.get('path', '~')}"))
register(Tool("read_text_file", "Read the first part of a text file. A file in a hidden or Library folder asks the "
              "user first.", schema({"path": P}, ["path"]), "Files", 1,
              read_text_file, lambda i: f"Read {i.get('path', 'a file')}", ask=_reads_private))
register(Tool("find_files", "Find files by name with Spotlight. Optional folder to search in.",
              schema({"name": P, "folder": P}, ["name"]), "Files", 1, find_files,
              lambda i: f"Searched files for {i.get('name', '')}"))
register(Tool("create_folder", "Create a new folder.", schema({"path": P}, ["path"]), "Files", 2, create_folder,
              lambda i: f"Creating folder {i.get('path', '')}"))
register(Tool("write_text_file", "Create a NEW text file (never overwrites).",
              schema({"path": P, "content": P}, ["path", "content"]), "Files", 2, write_text_file,
              lambda i: f"Creating file {i.get('path', '')}"))
register(Tool("move_to_trash", "Move a file or folder to the Trash (recoverable). Asks the user first.",
              schema({"path": P}, ["path"]), "Files", 3, move_to_trash,
              lambda i: f"Move {i.get('path', '')} to the Trash"))
register(Tool("move_or_rename", "Move or rename a file or folder. Never overwrites anything.",
              schema({"source": P, "destination": P}, ["source", "destination"]), "Files", 2, move_or_rename,
              lambda i: f"Move {i.get('source', '')} to {i.get('destination', '')}"))
register(Tool("run_command", "Run a shell command (zsh, 60 second limit). Harmless commands just run; ones "
              "that delete, install, send or change things ask the user first. Dangerous commands are blocked.",
              schema({"command": P}, ["command"]), "System", 3, run_command,
              lambda i: f"Run the command: {names.short(i.get('command', ''), 120)}",
              ask=lambda i: is_risky_command(i.get("command", ""))))
