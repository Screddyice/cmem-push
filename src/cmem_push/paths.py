"""Which changed files a rule is about, what a diff adds, how big it is, and the gates built on those.

Nothing here reads the config: every function takes plain values (globs, numbers, lists of dicts).

Globs start at the repo root and use "/". `*` and `?` stay inside one name, `[abc]` and `[!abc]` are
one character, `**` as a whole name is any number of folders (none included), and a trailing `/` or
`/**` is everything under a folder. `README.md` is the one at the root; `**/README.md` is all of them.
Paths are the names git prints for changed files: from the repo root, with no `..` in them.
"""
import functools
import os
import re
import subprocess
from dataclasses import asdict, dataclass, field

from . import CmemError, gitio

# Left out of every size count, by file name, in any folder.
LOCKFILES = frozenset({
    "package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml", "bun.lock", "bun.lockb",
    "deno.lock", "Cargo.lock", "poetry.lock", "uv.lock", "Pipfile.lock", "pdm.lock", "Gemfile.lock",
    "composer.lock", "go.sum", "flake.lock", "mix.lock", "pubspec.lock", "Podfile.lock", "Package.resolved",
    "packages.lock.json", "gradle.lockfile",
})
GROUPS = ("generated", "forbidden", "protected", "flagged")
_LINES = re.compile(r"[^\n]*\n|[^\n]+")  # str.splitlines would also cut at \r, form feeds and the like
_HUNK = re.compile(r"@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")
_ESCAPES = {b"a": b"\a", b"b": b"\b", b"t": b"\t", b"n": b"\n", b"v": b"\v", b"f": b"\f", b"r": b"\r"}
# The same diff for everyone, whatever the person's git config says, and no program the repo names is run.
_DIFF = ("diff", "--no-color", "--no-ext-diff", "--no-textconv", "--no-relative", "-M", "-l1000", "--unified=3",
         "--inter-hunk-context=0", "--diff-algorithm=myers", "--indent-heuristic", "--submodule=short",
         f"-O{os.devnull}", "--src-prefix=a/", "--dst-prefix=b/")
# Settings with no flag of their own, and the person's own attributes file, which could hide any file.
_PINNED = ("-c", "core.quotePath=true", "-c", "diff.suppressBlankEmpty=false",
           "-c", f"core.attributesFile={os.devnull}")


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


@dataclass(frozen=True)
class FileDiff:
    """One file's part of a unified diff. header + hunks is exactly the text that was read."""
    path: str  # the new name, or the old one for a deleted file
    old_path: str
    header: str  # from "diff --git" to the first hunk
    hunks: tuple = ()  # each from its "@@" line to the next
    binary: bool = False

    @property
    def text(self) -> str:
        return self.header + "".join(self.hunks)


def _unquote(name: str) -> str:
    """Undo git's quoting of a name: "caf\\303\\251.txt" is café.txt."""
    if len(name) < 2 or name[0] != '"' or name[-1] != '"':
        return name

    def one(found):
        code = found[1]
        return bytes([int(code, 8)]) if len(code) == 3 else _ESCAPES.get(code, code)

    raw = re.sub(rb"\\([0-7]{3}|.)", one, name[1:-1].encode("utf-8", "surrogateescape"), flags=re.S)
    return raw.decode("utf-8", "surrogateescape")


def _side(name: str, prefix: str):
    name = _unquote(name[:-1] if name.endswith("\t") else name)  # git adds a tab after a name with a space
    return None if name == "/dev/null" else name.removeprefix(prefix)


def _file(header: list, hunks: list) -> FileDiff:
    old = new = None
    start = next(at for at, line in enumerate(header) if line.startswith("diff --git "))
    for line in header[start + 1:]:
        line = line.rstrip("\n")
        if line.startswith("--- "):
            old = _side(line[4:], "a/")
        elif line.startswith("+++ "):
            new = _side(line[4:], "b/")
        elif line.startswith(("rename from ", "copy from ")):
            old = _unquote(line.split(" ", 2)[2])
        elif line.startswith(("rename to ", "copy to ")):
            new = _unquote(line.split(" ", 2)[2])
    if old is None and new is None:  # a mode change, a binary file, an empty file: both names are the same
        both = header[start].rstrip("\n").removeprefix("diff --git ")
        half = (len(both) - 1) // 2
        old, new = _side(both[:half], "a/"), _side(both[half + 1:], "b/")
        if both[half:half + 1] != " " or old != new:
            old = new = _side(both.rpartition(" b/")[2] or both, "b/")
    binary = any(line.startswith(("Binary files ", "GIT binary patch")) for line in header)
    return FileDiff(new or old, old or new, "".join(header), tuple("".join(hunk) for hunk in hunks), binary)


def split_diff(diff_text: str) -> list[FileDiff]:
    """A unified git diff (a/ and b/ prefixes) as one FileDiff per file, with every byte kept.

    Inside a hunk every line starts with a space, "+", "-" or a backslash, so an added line that reads
    "+++ b/x" is never taken for a header. That holds only for text that still has git's own line ends:
    read it with diff() here, not through a reader that turns a lone carriage return into a newline.
    Text before the first file stays with the first file. Text with no file in it is an error.
    """
    files, header, hunks, seen = [], [], [], False
    for line in _LINES.findall(diff_text):
        if line.startswith("diff --git "):
            if seen:
                files.append(_file(header, hunks))
                header = []
            header.append(line)
            hunks, seen = [], True
        elif seen and _HUNK.match(line):
            hunks.append([line])
        else:  # a line of a hunk, a header line, or text before the first file
            (hunks[-1] if hunks else header).append(line)
    if not seen:
        if diff_text.strip():
            raise CmemError("this is not a unified git diff: no line starts with 'diff --git'")
        return []
    return [*files, _file(header, hunks)]


def added_lines(diff_text: str) -> list[tuple]:
    """Every line the diff adds: (path, line number in the new file, text without the "+")."""
    out = []
    for item in split_diff(diff_text):
        for hunk in item.hunks:
            lines = _LINES.findall(hunk)
            number = int(_HUNK.match(lines[0])[1])
            for line in lines[1:]:
                if line[0] == "+":
                    out.append((item.path, number, line[1:].removesuffix("\n").removesuffix("\r")))
                number += line[0] in "+ \n"  # a context line some tool stripped to nothing still counts
    return out


def pattern_hits(diff_text: str, patterns) -> list[dict]:
    """gates.patterns: each {"name", "pattern", "paths"} is a regex that may not appear in an added line.

    "paths" (optional globs) limits the rule to those files. A hit is {"name", "path", "line", "text"}.
    A pattern that matches an empty line is a config error: it would flag every added line.
    """
    rules = []
    for entry in patterns or []:
        if not isinstance(entry, dict) or not all(
                isinstance(entry.get(key), str) and entry[key] for key in ("name", "pattern")):
            raise _config(f'gates.patterns: an entry needs a "name" and a "pattern", got {entry!r}')
        try:
            regex = re.compile(entry["pattern"])
        except re.error as exc:
            raise _config(f'gates.patterns: "{entry["name"]}" is not a valid regex: {exc}') from None
        if regex.search(""):
            raise _config(f'gates.patterns: "{entry["name"]}" matches an empty line, so it would flag every '
                          "added line")
        rules.append((entry["name"], regex, _globs(entry.get("paths") or [], "gates.patterns paths")))
    return [{"name": name, "path": path, "line": number, "text": text}
            for path, number, text in (added_lines(diff_text) if rules else [])
            for name, regex, globs in rules
            if (not globs or any(glob.match(path) for glob in globs)) and regex.search(text)]


@dataclass(frozen=True)
class Size:
    """How big a change is for review. sizes is path -> bytes of its diff; left_out is path -> why."""
    bytes: int = 0
    files: int = 0
    sizes: dict = field(default_factory=dict)
    left_out: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


def _git(repo, base: str, *args, input: bytes = b"") -> bytes:
    """git with bytes out, so a diff is measured as it is: no newline or encoding changes.

    Attributes (binary, -diff, linguist-generated, a diff driver) are read from base's .gitattributes,
    not from the files checked out, so a change cannot hide its own files by marking them.
    """
    try:
        done = subprocess.run(["git", *_PINNED, f"--attr-source={base}", *args], cwd=repo, input=input,
                              capture_output=True, env={**os.environ, "GIT_ATTR_NOSYSTEM": "1"})
    except (OSError, ValueError) as exc:  # no git, or a ref with a NUL in it
        raise gitio.GitError(f"cannot run git: {exc}") from None
    if done.returncode:
        said = done.stderr.decode(errors="replace").strip()
        old = "unknown option" in said and "attr-source" in said
        raise gitio.GitError(f"git {args[0]} failed: " + ("git 2.41 or newer is needed. " if old else "") + said)
    return done.stdout


def diff(repo, base: str, head: str) -> str:
    """The unified=3 diff of base to head, byte for byte, whatever the person's git settings say.

    Use this text for split_diff, added_lines, pattern_hits and pieces.cut. Encode it with
    ("utf-8", "surrogateescape") to get git's bytes back. Names that are not plain ASCII are quoted.
    Which files are binary is decided by their content and by base's .gitattributes. The repo's own
    .git/info/attributes still counts: it belongs to whoever runs this, and no change can write it.
    """
    for ref in (base, head):
        if not isinstance(ref, str) or not ref or ref.startswith("-"):
            raise gitio.GitError(f"refusing {ref!r}: it is not a ref git would read as a name")
    return _git(repo, base, *_DIFF, base, head, "--").decode("utf-8", "surrogateescape")


def measure(repo, base: str, head: str, exclude=()) -> Size:
    """Bytes and file count of `git diff --unified=3 base head`, as a reviewer would be sent it.

    Left out, each with its reason in left_out: lockfiles (LOCKFILES, by file name), files matching an
    exclude glob, files the base's .gitattributes mark linguist-generated, and files git shows as binary.
    The base decides what is generated or binary, so a change cannot shrink itself by marking its own
    files. Pass the merge base as base to measure a branch the way a pull request shows it.
    """
    excluded = list(zip(exclude, _globs(exclude, "limits.exclude")))
    files = split_diff(diff(repo, base, head))
    generated = set()
    if files:
        asked = "".join(item.path + "\0" for item in files).encode("utf-8", "surrogateescape")
        told = _git(repo, base, "check-attr", "-z", "--stdin", "linguist-generated", input=asked)
        parts = told.decode("utf-8", "surrogateescape").split("\0")
        generated = {path for path, value in zip(parts[::3], parts[2::3]) if value in ("set", "true")}
    sizes, left_out = {}, {}
    for item in files:
        glob = next((glob for glob, regex in excluded if regex.match(item.path)), None)
        if item.path.rpartition("/")[2] in LOCKFILES:
            left_out[item.path] = "lockfile"
        elif glob is not None:
            left_out[item.path] = f"excluded by {glob}"
        elif item.path in generated:
            left_out[item.path] = "generated (linguist-generated)"
        elif item.binary:
            left_out[item.path] = "binary"
        else:
            sizes[item.path] = sizes.get(item.path, 0) + len(item.text.encode("utf-8", "surrogateescape"))
    return Size(bytes=sum(sizes.values()), files=len(sizes), sizes=sizes, left_out=left_out)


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


def size_gate(size, diff_bytes: int, files: int) -> list[str]:
    """limits.diff_bytes and limits.files. size is a Size, or a dict with "bytes" and "files"."""
    got = size.to_dict() if isinstance(size, Size) else size if isinstance(size, dict) else {}
    if not all(type(got.get(key)) is int for key in ("bytes", "files")):
        raise CmemError(f'the size gate needs whole numbers for "bytes" and "files", got {size!r}')
    failures = []
    if got["bytes"] > diff_bytes:
        failures.append(f"size limit (limits.diff_bytes): the diff is {got['bytes']:,} bytes, over the limit "
                        f"of {diff_bytes:,}. Split the change into smaller pull requests.")
    if got["files"] > files:
        failures.append(f"size limit (limits.files): the change touches {got['files']:,} files, over the "
                        f"limit of {files:,}. Split the change into smaller pull requests.")
    return failures
