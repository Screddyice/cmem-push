"""The change a diff makes, as a short hash that a pass can belong to.

    changes.digest(diff)    16 hex characters

The hash covers each file's name, what happened to the file (new, deleted, renamed, a new mode) and
every line added or removed, in order. Line numbers, the unchanged lines around a change and git's
object ids are left out: those move when a part lower in a stack changes, and the change under review
does not. A binary file has no lines to compare, so its object ids are what it is known by.

What that gives up: the same lines added at another place in the same file have the same hash.
"""
import hashlib

from . import paths

_FATE = ("new file mode ", "deleted file mode ", "old mode ", "new mode ", "rename from ", "rename to ",
         "copy from ", "copy to ")


def digest(diff: str) -> str:
    """16 hex characters that stand for what this unified git diff changes."""
    seen = hashlib.sha256()

    def add(text: str) -> None:  # the length first, so two texts can never run together into a third
        data = text.encode("utf-8", "surrogateescape")
        seen.update(b"%d:" % len(data) + data)

    for item in paths.split_diff(diff):
        kept = [line for line in item.header.split("\n") if line.startswith(_FATE)
                or item.binary and not line.startswith("similarity ")]
        lines = list(_changed(item.hunks))
        for group in ([item.path, item.old_path], kept, lines):
            add(str(len(group)))
            for text in group:
                add(text)
    return seen.hexdigest()[:16]


def _changed(hunks):
    """The added and removed lines, each with its sign, and git's note on one that ends without a newline."""
    for hunk in hunks:
        last = ""
        for line in hunk.split("\n")[1:]:  # the first line is the "@@" one
            if line[:1] in ("+", "-") or (line[:1] == "\\" and last in ("+", "-")):
                yield line
            last = line[:1]
