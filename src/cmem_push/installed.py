"""What install put on this machine, and where each agent looks for skills.

CMEM_PUSH_HOME/install.json lists the checkout install cloned, every link it made and the launcher it
wrote, and the files of each hourly schedule. Install replaces or removes a path only when it is in that list and still is what was put
there, so nothing a person made is ever touched.
"""
import hashlib
import json
import os
import secrets
import shlex
import sys
from pathlib import Path

from . import CmemError, config, gitio

FILE = "install.json"
MARK = "cmem-push-install"  # a file in the .git of a checkout install cloned: the id its entry in FILE holds
NAMED = ("CLAUDE_CONFIG_DIR", "CODEX_HOME")  # an agent's own variable for a config folder somewhere else
MORE = "CMEM_PUSH_AGENT_DIRS"  # further config folders, separated like PATH
BIN = "CMEM_PUSH_BIN"  # the folder the cmem-push launcher goes in (default ~/.local/bin)
WELL_KNOWN = (".claude", ".codex", ".cursor", ".gemini", ".agents", ".config/opencode")  # under the home folder


def agent_dirs() -> tuple[list[Path], list[str]]:
    """Each agent config folder that exists, once per skills folder, and a note per named one that does not."""
    named = [(name, os.environ.get(name, "")) for name in NAMED]
    named += [(MORE, entry) for entry in os.environ.get(MORE, "").split(os.pathsep)]
    wanted = [(name, Path(entry).expanduser()) for name, entry in named if entry.strip()]
    wanted += [("", Path.home() / name) for name in WELL_KNOWN]
    found, seen, notes = [], set(), []
    for name, folder in wanted:
        if not folder.is_dir():
            if name:  # someone pointed at it, so say that it was passed over
                notes.append(f"{name} names {folder}, which is not a folder: skipped")
            continue
        skills = (folder / "skills").resolve()  # two agents can share one skills folder through a link
        if skills not in seen:
            seen.add(skills)
            found.append(folder)
    return found, notes


def launcher() -> Path:
    given = os.environ.get(BIN, "").strip()
    return (Path(given).expanduser() if given else Path.home() / ".local" / "bin") / "cmem-push"


def launcher_text(checkout: Path, channel: str) -> str:
    """A shell script that runs the channel's code with the python that installed it.

    -P keeps the folder it is run from off the import path, so a cmem_push or json.py in a repo
    under review is never loaded in place of the real one. PYTHONDONTWRITEBYTECODE keeps python,
    and every command the tool starts, from writing its cache into the checkout: uninstall keeps a
    checkout that holds a file git does not know, and must not take the tool's own cache for
    someone's work.
    """
    if not sys.executable:
        raise CmemError("cannot tell which python is running, so no launcher can be written")
    return ("#!/bin/sh\n"
            f"# cmem-push, {channel} channel. Written by `cmem-push install`: run that again to update it, or\n"
            "# with --uninstall to remove it. A copy someone edited is left alone from then on.\n"
            f"PYTHONPATH={shlex.quote(str(checkout / 'src'))}${{PYTHONPATH:+:$PYTHONPATH}}\n"
            "PYTHONDONTWRITEBYTECODE=1\n"
            "export PYTHONPATH PYTHONDONTWRITEBYTECODE\n"
            f'exec {shlex.quote(sys.executable)} -P -m cmem_push "$@"\n')


def on_path(folder: Path) -> bool:
    entries = [entry for entry in os.environ.get("PATH", "").split(os.pathsep) if entry]
    return any(Path(entry).expanduser().resolve() == folder.resolve() for entry in entries)


def real(path: Path) -> Path:
    """The one name of a link or file, whichever way its folder was reached. The path itself is not followed."""
    return path.parent.resolve() / path.name


def digest(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return ""


class Made:
    """The list of what install created: path -> {"kind", "channel", "target"}. A launcher and a schedule
    file also have "sha256", and a checkout has "mark"; the target of a schedule file is the repo it is for, and
    of a checkout the origin it was cloned from."""

    def __init__(self):
        self.path, self.entries = config.home() / FILE, {}
        if not self.path.exists():
            return
        try:
            self.entries = json.loads(self.path.read_text(encoding="utf-8"))["made"]
            if not (isinstance(self.entries, dict) and all(isinstance(e, dict) for e in self.entries.values())):
                raise ValueError("it does not hold a list of what was made")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise CmemError(f"cannot read {self.path} ({exc}). It records what install created, and without it "
                            "install changes nothing. Fix the file, or remove it together with the links it "
                            "listed.") from None

    def ours(self, path: Path) -> bool:
        """True when install made this and it still is what install made: a link that points where it
        was pointed, a launcher or schedule file with the text that was written, a checkout that
        still carries the mark left in its .git and follows the same origin. One recorded without a mark
        cannot be told from someone's own clone, so it is not ours."""
        entry = self.entries.get(str(path)) or {}
        kind = entry.get("kind")
        if kind == "link":
            return path.is_symlink() and os.readlink(path) == entry.get("target")
        if path.is_symlink():
            return False
        if kind in ("launcher", "schedule"):
            return path.is_file() and digest(path) == entry.get("sha256")
        if kind != "checkout" or not entry.get("mark"):
            return False
        try:
            mark = (path / ".git" / MARK).read_text(encoding="utf-8").strip()
        except (OSError, ValueError):
            return False
        return mark == entry["mark"] and gitio.origin_url(path) == entry.get("target")

    def of(self, channel: str, *kinds) -> list[Path]:
        return [Path(path) for path, entry in self.entries.items()
                if entry.get("channel") == channel and entry.get("kind") in kinds]

    def links(self) -> list[Path]:
        return [Path(path) for path, entry in self.entries.items() if entry.get("kind") == "link"]

    def add(self, path: Path, kind: str, channel: str, target, **more) -> None:
        self.entries[str(path)] = {"kind": kind, "channel": channel, "target": str(target), **more}

    def add_clone(self, checkout: Path, channel: str) -> None:
        """Record a checkout install has just cloned, with a mark in its .git that no other folder carries."""
        mark = secrets.token_hex(16)
        (checkout / ".git" / MARK).write_text(mark + "\n", encoding="utf-8")
        self.add(checkout, "checkout", channel, gitio.origin_url(checkout), mark=mark)

    def drop(self, path: Path) -> None:
        self.entries.pop(str(path), None)

    def save(self) -> None:
        """Written whole to a new file and moved into place, so a stopped run cannot leave half a list."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fresh = self.path.with_name(self.path.name + ".new")
        fresh.write_text(json.dumps({"made": self.entries}, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(fresh, self.path)
