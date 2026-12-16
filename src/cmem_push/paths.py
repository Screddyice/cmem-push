"""Which changed files a rule is about, and the gates built on that.

Nothing here reads the config: every function takes plain values (globs, lists of dicts).

Globs start at the repo root and use "/". `*` and `?` stay inside one name, `[abc]` and `[!abc]` are
one character, `**` as a whole name is any number of folders (none included), and a trailing `/` or
`/**` is everything under a folder. `README.md` is the one at the root; `**/README.md` is all of them.
Paths are the names git prints for changed files: from the repo root, with no `..` in them.
"""
import functools
import re

from . import CmemError

GROUPS = ("generated", "forbidden", "protected", "flagged")


def _config(message: str) -> CmemError:
    return CmemError(message, exit_code=2)


@functools.lru_cache(maxsize=None)
def _translate(glob: str):
    """The regex for one glob, or None when nothing is left once the root markers are gone."""
    names = [name for name in glob.split("/") if name not in ("", ".")]
    if not names:
        return None
    if glob.endswith("/"):
        names.append("**")
    out = []
    for at, name in enumerate(names):
        last = at == len(names) - 1
        if name == "**":
            out.append(".+" if last else "(?:[^/]+/)*")
            continue
        spot = 0
        while spot < len(name):
            char = name[spot]
            # a ] right after the opening [, [! or [^ is a member of the class, not its end
            close = name.find("]", spot + 2 + (name[spot + 1:spot + 2] in ("!", "^"))) if char == "[" else -1
            if char == "*":
                out.append("[^/]*")
            elif char == "?":
                out.append("[^/]")
            elif close > 0:
                inside = name[spot + 1:close]
                inside = "^/" + inside[1:] if inside[0] in "!^" else inside  # never a slash
                out.append("[" + inside.replace("\\", "\\\\").replace("]", "\\]") + "]")
                spot = close
            else:
                out.append(re.escape(char))
            spot += 1
        out.append("" if last else "/")
    try:
        return re.compile("".join(out) + r"\Z", re.S)
    except re.error:  # a character class such as [z-a]
        return None


def _pattern(glob, where: str):
    regex = _translate(glob) if isinstance(glob, str) and glob.strip() else None
    if regex is None:
        raise _config(f"{where}: {glob!r} is not a glob (it must be text that names at least one file)")
    return regex


def _globs(globs, where: str) -> list:
    if isinstance(globs, (str, bytes)) or not isinstance(globs, (list, tuple, set, frozenset)):
        raise _config(f"{where}: expected a list of globs, got {globs!r}")
    return [_pattern(glob, where) for glob in globs]


def _clean(path: str) -> str:
    """A path without its root markers, read the way a glob is: /a, ./a and a//b are a and a/b."""
    return "/".join(name for name in path.split("/") if name not in ("", "."))


def _names(names) -> list[str]:
    """The changed files, checked: one name passed as text would be read letter by letter and match no rule."""
    if isinstance(names, (str, bytes)) or names is None:
        raise TypeError(f"expected a list of file names, got {names!r}")
    names = list(names)
    if not all(isinstance(name, str) for name in names):
        raise TypeError(f"expected a list of file names, got {names!r}")
    return names


def matches(path: str, globs, where: str = "globs") -> bool:
    """True when path (from the repo root) matches at least one of the globs."""
    return any(regex.match(_clean(path)) for regex in _globs(globs, where))


def _rules(entries, group: str) -> list[dict]:
    """Group entries as dicts. An entry is a glob, or {"glob", "why"} with "owners" for protected."""
    where, rules = f"paths.{group}", []
    if entries is not None and not isinstance(entries, (list, tuple)):  # a bare string would be read letter by letter
        raise _config(f"{where}: expected a list of entries, got {entries!r}")
    for entry in entries or []:
        rule = {"glob": entry} if isinstance(entry, str) else entry
        if not isinstance(rule, dict):
            raise _config(f'{where}: an entry is a glob or an object with a "glob", got {entry!r}')
        owners = rule.get("owners", [])
        if not isinstance(owners, list) or not all(isinstance(owner, str) and owner.strip() for owner in owners):
            raise _config(f'{where}: "owners" must be a list of logins, got {owners!r}')
        rules.append({"glob": rule.get("glob"), "why": str(rule.get("why") or ""), "owners": list(owners),
                      "regex": _pattern(rule.get("glob"), where)})
    return rules


def groups(names, generated=(), forbidden=(), protected=(), flagged=()) -> dict:
    """Which changed files fall in which group: {"generated": [hit], "forbidden": ..., ...}.

    A hit is {"path", "glob", "why"}, with "owners" as well under "protected". A file that matches two
    entries of a group gives two hits, so every rule that applies is named. Hits follow the order of names.
    """
    found, names = {}, _names(names)
    for group, entries in zip(GROUPS, (generated, forbidden, protected, flagged)):
        rules = _rules(entries, group)
        found[group] = hits = []
        for name in names:
            for rule in rules:
                if rule["regex"].match(_clean(name)):
                    hit = {"path": name, "glob": rule["glob"], "why": rule["why"]}
                    hits.append({**hit, "owners": rule["owners"]} if group == "protected" else hit)
    return found


def readme_gate(names, required: bool = True) -> list[str]:
    """gates.readme: a change must touch the README.md at the repo root."""
    names = _names(names)
    if not required or not names or any(_clean(name).lower() == "readme.md" for name in names):
        return []
    return ["README rule (gates.readme): this change does not touch README.md. Say in the README what "
            "the change means for the people who use or run this."]


def forbidden_gate(names, forbidden=(), generated=()) -> list[str]:
    """paths.forbidden and paths.generated: files no pull request may change."""
    found = groups(names, generated=generated, forbidden=forbidden)
    return [*(f"forbidden path (paths.forbidden): {hit['path']} matches {hit['glob']}"
              + (f": {hit['why']}" if hit["why"] else "") for hit in found["forbidden"]),
            *(f"generated file (paths.generated): {hit['path']} matches {hit['glob']}"
              + (f" ({hit['why']})" if hit["why"] else "") + ". Built output does not land from a pull "
              "request; change its source instead." for hit in found["generated"])]


def protected_gate(names, protected, author, approved: bool) -> list[str]:
    """paths.protected: only an owner may change these, unless the pull request is approved.

    An author with no login (None or "") is unknown and owns nothing. An entry with no owners can only
    be changed by an approved pull request.
    """
    names, failures = _names(names), []
    if approved:
        return []
    for hit in groups(names, protected=protected)["protected"]:
        if str(author or "").lower() not in {owner.lower() for owner in hit["owners"]} or not author:
            owners = ", ".join(hit["owners"]) or "none listed"
            failures.append(f"protected path (paths.protected): {hit['path']} matches {hit['glob']}"
                            + (f" ({hit['why']})" if hit["why"] else "")
                            + f". {author or 'An unknown author'} is not an owner (owners: {owners}) and "
                            "the pull request is not approved.")
    return failures
