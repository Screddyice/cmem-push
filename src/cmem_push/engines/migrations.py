"""The migration files of a git ref, and how production's set compares with a candidate's.

Files are read from git objects, never from the work tree, so a file that is not committed can neither
pass nor fail a check. A migration is a .sql file directly in the folder; they run in the order of the
number each name starts with, and names without a number run by name.
"""
import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from .. import CmemError, gitio


@dataclass
class Set:
    """Both refs' migrations in running order, the ones only the candidate has, and what is wrong."""
    production: list[str]
    candidate: list[str]
    pending: list[str]
    blocking: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _inside(folder) -> str:
    path = PurePosixPath(str(folder))
    if not str(folder).strip() or str(folder).startswith("-") or path.is_absolute() or ".." in path.parts:
        raise CmemError(f'"database.migrations" must be a folder inside the repo, not {str(folder)!r}', exit_code=2)
    return str(path)


def plain(ref) -> str:
    """ref as one git argument: never empty, never something git would read as an option."""
    if not str(ref).strip() or str(ref).startswith("-"):
        raise gitio.GitError(f"refusing {str(ref)!r}: git would read it as an option, not a name")
    return str(ref)


def listing(repo, ref, folder) -> dict[str, str] | None:
    """{file name: blob id} of the migrations at ref. None when the folder is not there at that ref; a
    ref git does not know is an error, never "no migrations"."""
    folder = _inside(folder)
    listed = gitio.git(repo, "ls-tree", "-z", "--full-tree", plain(ref), "--", f"{folder}/")
    entries = [entry.partition("\t") for entry in listed.split("\0") if entry]
    if not entries:
        return None
    found = {}
    for meta, _, path in entries:
        name = PurePosixPath(path).name
        if meta.split()[1] == "blob" and name.endswith(".sql"):
            found[name] = meta.split()[2]
    return {name: found[name] for name in ordered(found)}


def text(repo, ref, folder, name) -> str:
    """One migration file as it is at ref."""
    return gitio.git(repo, "cat-file", "blob", f"{plain(ref)}:{_inside(folder)}/{name}")


def _key(name: str):
    number = re.match(r"\d+", name)
    return (0, int(number[0]), name) if number else (1, 0, name)


def ordered(names) -> list[str]:
    """Running order: by the number a name starts with, then by name; names without a number come last."""
    return sorted(names, key=_key)


def compare(production: dict, candidate: dict) -> Set:
    """Every migration production ran must still be there, unchanged, and new ones must run after them."""
    found = Set(ordered(production), ordered(candidate), ordered(set(candidate) - set(production)))
    for name in found.production:
        if name not in candidate:
            found.blocking.append(f"migration {name} is on production but not on the candidate. A migration that "
                                  "has run is never removed.")
        elif candidate[name] != production[name]:
            found.blocking.append(f"migration {name} was changed after production ran it. Production will not "
                                  "run it again, so put the change in a new migration.")
    last = found.production[-1] if found.production else None
    for name in found.pending:
        if last and _key(name) < _key(last):
            found.blocking.append(f"new migration {name} sorts before {last}, which production already ran, so "
                                  "a tool that runs migrations in order would skip it. Give it a later number.")
    by_name = sorted(candidate)
    if by_name != found.candidate:
        first = next(a for a, b in zip(by_name, found.candidate) if a != b)
        found.warnings.append(f"the migration files do not sort the same by number and by name ({first} sorts by "
                              "name ahead of its number). This check runs them by number. Pad the numbers "
                              "(0009, 0010) so every tool agrees.")
    return found


def _is(value: str, name: str) -> bool:
    """Whether a value from a migration tool's own table means this file: its name, its name without
    .sql, or its number however it is padded."""
    number = re.match(r"\d+", name)
    return value in (name, name.removesuffix(".sql")) or bool(number and value.isdigit() and int(value) == int(number[0]))


def drift(names, applied, who: str, whose: str) -> list[str]:
    """What a live database says it applied against the migrations it should have: both ways block."""
    unknown = [value for value in dict.fromkeys(applied) if not any(_is(value, name) for name in names)]
    missing = [name for name in names if not any(_is(value, name) for value in applied)]
    return ([f"{who} says it applied {value}, which is not one of {whose}'s migrations" for value in unknown]
            + [f"{who} has not applied {name}" for name in missing])
