"""Give every part of a split change its own part of the README change.

    notes = readme.share(parts, "README.md", before, after, limit_bytes, limit_files)

The README rule (gates.readme) asks each pull request to say what it means for the people who use the
repo, and that holds for the parts of a stack too. share() cuts the README's change into bits (a
paragraph with its heading, a changed line, a list item when there are few paragraphs), gives each bit
to the part whose files it names, and puts what the README says after each part in part["readme"].
The last part ends with exactly the README of the whole change. Nothing is written that the author did
not write, so a change with fewer bits than parts leaves some parts without one, and the notes say so.
"""
import re
from difflib import SequenceMatcher
from pathlib import PurePosixPath

_LINES = re.compile(r"[^\n]*\n|[^\n]+")
_FENCE = re.compile(r"^\s*(?:```|~~~)")
_ITEM = re.compile(r"^(?:[-*+]\s|\d+[.)]\s|\|)")
_RULE = re.compile(r"\|[\s:|]*-[\s:|-]*$")  # the line of dashes under a table's header
_HEADER = 120  # bytes of a file's diff header, a little more than git writes


def _size(lines) -> int:
    return sum(len(line.encode()) + 1 for line in lines)


def _blocks(lines: list, fine: bool) -> list[list]:
    """Inserted lines cut into paragraphs, each with the blank lines after it. A heading stays with what
    follows it and a code fence is never cut. fine also cuts between list items and table rows, but a
    table's header, its line of dashes and its first row stay together."""
    blocks, fenced, blank, heading, table = [[]], False, False, False, 0
    for at, line in enumerate(lines):
        table = table + 1 if line.startswith("|") else 0
        rule = at - table + 2  # where the line of dashes is when this table has one
        item = fine and _ITEM.match(line) and not (0 < table <= 3 and rule < len(lines) and _RULE.match(lines[rule]))
        if any(map(str.strip, blocks[-1])) and not fenced and line.strip() and not heading and (blank or item):
            blocks.append([])
        if line.strip():
            heading = not fenced and line.startswith("#")
        blocks[-1].append(line)
        fenced, blank = fenced ^ bool(_FENCE.match(line)), not line.strip()
    return blocks


def _slide(old: list, new: list, ops: list, at: int) -> tuple[int, int, int]:
    """Where an insertion starts and ends. The same text can often be read as inserted a few lines up or
    down; the reading that starts after a blank line is the one that cuts into whole paragraphs."""
    _, spot, _, start, end = ops[at]
    up = ops[at - 1][2] - ops[at - 1][1] if at else 0
    down = ops[at + 1][2] - ops[at + 1][1] if at + 1 < len(ops) else 0
    shifts = [0]
    while -shifts[-1] < up and new[start + shifts[-1] - 1] == new[end + shifts[-1] - 1]:
        shifts.append(shifts[-1] - 1)
    ahead = 0
    while ahead < down and new[start + ahead] == new[end + ahead]:
        ahead += 1
        shifts.append(ahead)
    best = next((by for by in shifts if start + by == 0 or not new[start + by - 1].strip()), 0)
    return spot + best, start + best, end + best


def bits(before: str, after: str, fine: bool = False) -> list[tuple]:
    """The change from before to after as (first old line, last old line, new lines): any set of them can
    be applied on its own, and all of them together give after."""
    old, new, found = _LINES.findall(before), _LINES.findall(after), []
    ops = SequenceMatcher(None, old, new, autojunk=False).get_opcodes()
    for at, (kind, first, last, start, end) in enumerate(ops):
        if kind == "insert":
            first, start, end = _slide(old, new, ops, at)
            found += [(first, first, block) for block in _blocks(new[start:end], fine)]
        elif kind != "equal":  # the first paragraph takes the old lines' place and the others come after it
            blocks = _blocks(new[start:end], fine)
            for one, two in zip(blocks, blocks[1:]):  # the blank line between two goes with the second
                while len(one) > 1 and not one[-1].strip():
                    two.insert(0, one.pop())
            found += [(first, last, blocks[0]), *((last, last, block) for block in blocks[1:])]
    return found


def apply(before: str, found: list, chosen) -> str:
    """before with only the chosen bits (their places in found) applied."""
    old, out, at = _LINES.findall(before), [], 0
    for place, (first, last, lines) in enumerate(found):
        out += old[at:first]
        at = first
        if place in chosen:
            out += lines
            at = last
    return "".join(out + old[at:])


def costs(before: str, found: list) -> list[int]:
    """The most bytes each bit adds to a diff: its own lines and three lines of context on both sides."""
    old = _LINES.findall(before)
    return [_size(lines) + _size(old[first:last]) + _size(old[max(0, first - 3):first]) + _size(old[last:last + 3]) + 30
            for first, last, lines in found]


def room(before: str, after: str, code_bytes: int, limit_bytes: int) -> int:
    """How many bytes of every part to keep free for its README bits, before the files are packed."""
    price = sorted(costs(before, bits(before, after)))
    parts = min(len(price), code_bytes // limit_bytes + 1)
    return min(_HEADER + max(sum(price) // parts, price[parts - 1]), limit_bytes // 3) if price else 0


def _names(part: dict) -> set:
    """The words a README would use for a part's files: each file's name without its ending."""
    return {stem for stem in (PurePosixPath(name).name.split(".")[0].lower() for name in part["files"]) if len(stem) > 2}


def _assign(found: list, parts: list) -> list[list]:
    """Which bits each part gets: the part a bit names most (the last of equals, where all it names is
    there), then one for every part that has none, then the rest to the last part."""
    given, free, named = [[] for _ in parts], [], [_names(part) for part in parts]
    for place, (_, _, lines) in enumerate(found):
        words = set(re.findall(r"\w+", "".join(lines).lower()))
        score, part = max((len(words & names), at) for at, names in enumerate(named))
        (given[part] if score else free).append(place)
    for at, mine in enumerate(given):
        if mine:
            continue
        giver = next((other for other in [*given[at - 1::-1][:at], *given[at + 1:]] if len(other) > 1), None)
        if free:
            mine.append(free.pop(0))
        elif giver:  # from an earlier part when one can spare it: late words are better than early ones
            mine.append(giver.pop())
    given[-1] += free
    return given


def share(parts: list, name: str, before: str, after: str, limit_bytes: int, limit_files: int) -> list[str]:
    """Add the README's change to parts, in place, and return notes. Each part that gets bits has name in
    its "files" and, in "readme", the README as it reads after that part. Bits no part has room for go
    into parts of their own at the end."""
    found = bits(before, after)
    if len(found) < len(parts):
        found = bits(before, after, fine=True)
    price, given = costs(before, found), _assign(found, parts)
    for part in parts:
        part["over"] = part["bytes"] > limit_bytes or part["count"] > limit_files
    over = []
    for at, mine in enumerate(given):  # what does not fit moves on to the next part with room
        mine[:0], over, full = over, [], parts[at]["over"]
        space = limit_bytes - parts[at]["bytes"] - _HEADER
        for place in list(mine):
            if price[place] > space and not (full and place == mine[0]):
                mine.remove(place)
                over.append(place)
            else:
                space -= price[place]
    while over:
        fits, total = [], _HEADER
        while over and (not fits or total + price[over[0]] <= limit_bytes):
            total += price[over[0]]
            fits.append(over.pop(0))
        parts.append({"units": [], "files": [], "bytes": 0, "count": 0, "over": False})
        given.append(fits)
    done, notes = set(), []
    for part, mine in zip(parts, given):
        done |= set(mine)
        if not mine:
            notes.append(f"the part with {', '.join(part['files'][:3])} has no {name} change of its own: the change to "
                         f"{name} could not be cut into one for every part. Add a line about it")
            continue
        part.update(files=[name, *part["files"]], units=[*part["units"], [name]], readme=apply(before, found, done),
                    bytes=part["bytes"] + _HEADER + sum(price[place] for place in mine), count=part["count"] + 1)
        part["over"] = part["bytes"] > limit_bytes or part["count"] > limit_files
    return notes
