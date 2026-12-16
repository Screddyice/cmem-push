"""Split a change that is too big: which files travel together, in what order, and in which part.

units() groups files, order() sorts the groups by their imports, pack() fills pull-request parts and
cut() splits one diff into pieces a reviewer can take one at a time. file_map() is the list of changed
files that goes with every piece. Nothing here reads the config, git or the disk: callers pass plain
values and a function that returns a file's text.
"""
import ast
import posixpath
import re

from . import CmemError, paths

_PY, _JS = {"py", "pyi"}, {"ts", "tsx", "js", "jsx", "mjs", "cjs", "mts", "cts"}
# Code whose imports order() does not read. Two units with any of these in them have no known order.
# Docs, data, styles and SQL are not here: they import nothing a test run would miss.
_UNREAD = {"go", "rs", "java", "kt", "kts", "groovy", "gradle", "rb", "php", "cs", "fs", "swift", "c", "h", "cc",
           "cpp", "cxx", "hpp", "hh", "hxx", "m", "mm", "scala", "ex", "exs", "erl", "hs", "ml", "clj", "cljs",
           "elm", "jl", "r", "pl", "pm", "zig", "nim", "sol", "sh", "bash", "zsh", "ps1", "lua", "dart", "vue",
           "svelte", "proto", "tf", "hcl", "graphql", "gql"}
_TEST_DIRS = {"tests", "test", "__tests__", "spec", "specs", "unit", "e2e", "integration"}
# What a test file's name says it tests: test_foo, foo_test, foo.test, foo.spec, foo-spec, FooTest, TestFoo.
# The capital T is what sets FooTest and JSONTest apart from latest and contest.
_TEST_NAMES = [re.compile(r"test_(.+)", re.I), re.compile(r"(.+)[._-](?:test|spec)", re.I),
               re.compile(r"(.+)Tests?"), re.compile(r"Test([A-Z].*)")]
# from "x", import "x", import("x"), require("x"), and the mock calls of jest and vitest.
_JS_IMPORT = re.compile(r"""(?:\bfrom\s*|\bimport\s*\(?\s*|\b(?:require|mock|doMock|requireActual|importActual)"""
                        r"""\s*\(\s*)(['"])([^'"\n]+)\1""")
_NOT_A_SUMMARY = re.compile(r"!|-\*-|coding[:=]|eslint|pylint|noqa|mypy:|type:|@ts-|vim:|SPDX|copyright", re.I)
# A quoted relative or aliased path, whatever it is handed to: jest.requireMock("./x"), new URL("./x", ...),
# lazy(`./x`). A list of function names always misses one. A bare "." counts only in the lines above.
_JS_PATH = re.compile(r"""(['"`])((?:\.{1,2}|[@~])/[^'"`\n$]+)\1""")


def _config(message: str) -> CmemError:
    return CmemError(message, exit_code=2)


def _ext(name: str) -> str:
    return name.rpartition("/")[2].rpartition(".")[2].lower() if "." in name.rpartition("/")[2] else ""


def _family(name: str):
    ext = _ext(name)
    return "py" if ext in _PY else "js" if ext in _JS else ext


def _subject(name: str):
    """The stem a test file's name points at (tests/test_foo.py -> foo), or None when it is not a test."""
    stem = name.rpartition("/")[2].rpartition(".")[0]
    return next((found[1] for found in (rule.fullmatch(stem) for rule in _TEST_NAMES) if found), None)


def _near(test: str, source: str) -> tuple:
    """How alike two files' folders are once test folders are set aside: shared endings, then beginnings."""
    one = [part for part in test.split("/")[:-1] if part not in _TEST_DIRS]
    two = source.split("/")[:-1]
    most = min(len(one), len(two))
    tail = next((n for n in range(most) if one[-1 - n] != two[-1 - n]), most)
    lead = next((n for n in range(most) if one[n] != two[n]), most)
    return tail, lead


def units(names, pairs=()) -> list[list[str]]:
    """Changed files grouped into units that must travel together, each sorted, in path order.

    A test joins the changed source its name points at (src/x/foo.py with tests/**/test_foo.py, foo.ts
    with foo.test.ts or foo.spec.ts, conn.go with conn_test.go, Foo.java with FooTest.java), in the same
    language; with several candidates, the one whose folders match best, or all that tie. Each entry of pairs
    (split.pairs) is a list of globs, or an object whose values are globs: every changed file that
    matches any of them is one unit. Every name ends up in exactly one unit.
    """
    names = sorted(set(names))
    leader = {name: name for name in names}

    def find(name):
        while leader[name] != name:
            leader[name] = name = leader[leader[name]]
        return name

    if pairs is not None and not isinstance(pairs, (list, tuple)):
        raise _config(f"split.pairs: expected a list of pairs, got {pairs!r}")
    for pair in pairs or []:
        globs = [glob for key, value in pair.items() if key not in ("why", "name")
                 for glob in (value if isinstance(value, list) else [value])] if isinstance(pair, dict) else pair
        if not isinstance(globs, (list, tuple)) or not globs:
            raise _config(f"split.pairs: a pair is a list of globs, got {pair!r}")
        together = [name for name in names if paths.matches(name, list(globs), "split.pairs")]
        for name in together[1:]:
            leader[find(name)] = find(together[0])
    sources = {}
    for name in names:
        if _subject(name) is None:
            sources.setdefault((_family(name), name.rpartition("/")[2].rpartition(".")[0]), []).append(name)
    for name in names:
        found = sources.get((_family(name), _subject(name)))
        best = max((_near(name, source) for source in found), default=None) if found else None
        for source in found or ():  # a tie joins them all: picking one would leave the other without its test
            if _near(name, source) == best:
                leader[find(source)] = find(name)
    grouped = {}
    for name in names:
        grouped.setdefault(find(name), []).append(name)
    return sorted(grouped.values())


def _python_imports(name: str, text: str, by_module: dict, owner: dict, unclear: set) -> set:
    found, wanted = set(), []
    folder = name.split("/")[:-1]
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Import):
            for alias in node.names:
                parts = alias.name.split(".")
                wanted += [".".join(parts[:end]) for end in range(1, len(parts) + 1)]
        elif isinstance(node, ast.ImportFrom) and node.level:  # relative: a path from this file's folder
            base = folder[:len(folder) - node.level + 1] + (node.module.split(".") if node.module else [])
            for parts in [base, *([*base, alias.name] for alias in node.names)]:
                found |= {path for path in ("/".join(parts) + ".py", "/".join([*parts, "__init__.py"]))
                          if path in owner}
        elif isinstance(node, ast.ImportFrom):
            parts = node.module.split(".")
            wanted += [".".join(parts[:end]) for end in range(1, len(parts) + 1)]
            wanted += [f"{node.module}.{alias.name}" for alias in node.names]
    for module in wanted:
        files = by_module.get(module, ())
        found |= set(files)
        if len(files) > 1:
            unclear.add(f"{name} imports {module}, which could be {' or '.join(sorted(files))}")
    return found


def _js_key(path: str) -> str:
    """What an import has to say to mean this file: no ending, no .d of a declaration file, no /index."""
    stem, _, ext = path.rpartition(".")
    return (stem if ext.lower() in _JS else path).removesuffix(".d").removesuffix("/index")


def _js_imports(name: str, text: str, by_key: dict, owner: dict, unclear: set) -> set:
    found = set()
    for spec in dict.fromkeys(spec for rule in (_JS_IMPORT, _JS_PATH) for _, spec in rule.findall(text)):
        if spec.startswith("."):  # the file with that very name, or else every file the name could mean
            path = posixpath.normpath(posixpath.join(posixpath.dirname(name), spec))
            files = {path} & set(owner) or set(by_key.get(_js_key(path), ()))
        elif spec.startswith(("@/", "~/")):  # a path alias: the changed files whose path ends like it
            rest = _js_key(spec[2:])
            files = {file for key, files in by_key.items() if key == rest or key.endswith("/" + rest)
                     for file in files}
        else:
            continue
        found |= files
        if len(files) > 1:
            unclear.add(f"{name} imports {spec}, which could be {' or '.join(sorted(files))}")
    return found


def order(units, read_file) -> dict:
    """Units ordered so none comes before a unit it imports from: {"units", "sure", "notes", "cycles"}.

    read_file(name) returns the file's text, or None for a file the change deletes. Python imports are
    read with ast. In JS and TS a regex reads import and require lines and every quoted path; only imports of other
    changed files count, and a Python test or conftest.py also needs each changed conftest.py above it.
    Ties keep the order given. Units that import each other, directly or in a longer ring, only pass
    their tests together, so they come back merged into one unit at the place of the first; each ring
    is listed in "cycles" by its units' first files and in "notes". "sure" is False, with the reason in
    "notes", when a file could not be read or parsed, when an import could mean two changed files (the
    unit then waits for both), or when two or more units hold code in a language not read here: the
    order is then a guess.

    The reading is a heuristic. An import that only shares its name with a changed file (import json
    beside a changed json.py) is taken to mean that file, which can hold a unit back or join two units
    but never lets one go too early. An import made some other way (a plugin name in a config file, a
    module built from a string) is not seen, and "sure" does not vouch for it: the caller still has to
    run each part's tests before it opens anything.
    """
    units = [list(unit) for unit in units]
    owner = {name: at for at, unit in enumerate(units) for name in unit}
    by_module, by_key, doubts, unclear, unread = {}, {}, [], set(), set()
    for name in owner:
        if _family(name) == "py":
            parts = name.rpartition(".")[0].split("/")
            parts = parts[:-1] if parts[-1] == "__init__" else parts
            for start in range(len(parts)):
                by_module.setdefault(".".join(parts[start:]), set()).add(name)
        elif _family(name) == "js":
            by_key.setdefault(_js_key(name), set()).add(name)
        elif _ext(name) in _UNREAD:
            unread.add("." + _ext(name))
    needs = [set() for _ in units]
    for name, at in owner.items():
        if _family(name) not in ("py", "js"):
            continue
        try:
            text = read_file(name)
            if text is None:
                continue
            found = (_python_imports(name, text, by_module, owner, unclear) if _family(name) == "py"
                     else _js_imports(name, text, by_key, owner, unclear))
        except CmemError:  # git itself failed: blocked, not a file that is hard to read
            raise
        except Exception as exc:  # unreadable or not valid code: the order is then a guess, and says so
            doubts.append(f"cannot read the imports of {name}: {type(exc).__name__}: {exc}")
            continue
        *folder, last = name.split("/")
        if _family(name) == "py" and (_subject(name) is not None or last == "conftest.py"):
            # pytest hands a test, and a conftest, every conftest.py in the folders above it
            above = {"/".join([*folder[:depth], "conftest.py"]) for depth in range(len(folder) + 1)}
            found |= above & set(owner)
        needs[at] |= {owner[file] for file in found} - {at}
    reach = []  # every unit a unit needs, directly or through others
    for at in range(len(units)):
        seen, todo = set(), list(needs[at])
        while todo:
            other = todo.pop()
            if other not in seen:
                seen.add(other)
                todo += needs[other]
        reach.append(seen)
    # Units that need each other only pass their tests together: each such ring becomes one unit, at
    # the place of its first member.
    first = [min([at, *(other for other in reach[at] if at in reach[other])]) for at in range(len(units))]
    rings = {lead: [at for at in range(len(units)) if first[at] == lead] for lead in sorted(set(first))}
    cycles = [[units[at][0] for at in ring] for ring in rings.values() if len(ring) > 1]
    doubts += sorted(unclear)
    if unread and len(units) > 1:
        doubts.append(f"imports are not read in {', '.join(sorted(unread))} files, so their order is not known")
    notes = [f"{' and '.join(cycle)} import each other, so they are one unit" for cycle in cycles] + doubts
    done, out = set(), []
    while len(out) < len(rings):  # no ring waits on itself any more, so one is always ready
        pick = next(lead for lead, ring in rings.items() if lead not in done
                    and {first[need] for at in ring for need in needs[at]} - {lead} <= done)
        done.add(pick)
        out.append([name for at in rings[pick] for name in units[at]])
    return {"units": out, "sure": not doubts, "notes": notes, "cycles": cycles}


def pack(units, sizes: dict, limit_bytes: int, limit_files: int) -> list[dict]:
    """Units, in order, packed into parts that fit: [{"units", "files", "bytes", "count", "over"}].

    sizes is path -> bytes of that file's diff (paths.measure(...).sizes). A file missing from it is one
    the size rule leaves out (a lockfile, generated output): it rides along and adds nothing to "bytes"
    or "count". A unit that is over a limit on its own is its own part with "over" set.
    """
    if limit_bytes < 1 or limit_files < 1:
        raise _config(f"size limits must be at least 1, got {limit_bytes} bytes and {limit_files} files")
    parts, open_part = [], None
    for unit in units:
        size = sum(sizes.get(name, 0) for name in unit)
        count = sum(name in sizes for name in unit)
        if (open_part is None or open_part["bytes"] + size > limit_bytes
                or open_part["count"] + count > limit_files):  # an oversized part is full: nothing joins it
            over = size > limit_bytes or count > limit_files
            open_part = {"units": [], "files": [], "bytes": 0, "count": 0, "over": over}
            parts.append(open_part)
        open_part["units"].append(list(unit))
        open_part["files"] += unit
        open_part["bytes"] += size
        open_part["count"] += count
    return parts


def _size(text: str) -> int:
    return len(text.encode("utf-8", "surrogateescape"))


def cut(diff_text: str, limit_bytes: int, pairs=()) -> list[dict]:
    """One unified diff as review pieces of at most limit_bytes, with every byte in exactly one piece.

    A piece is {"files", "diff", "prefix", "bytes", "partial", "over"}. A source file's diff stays with
    its tests' diff (units(), with the same pairs) when the two fit. A file is cut only when it alone is
    over the limit, and then between hunks: it is listed in "partial", and a piece that starts in the
    middle of a file has that file's header in "prefix". Send prefix + diff; "bytes" counts both. A
    single hunk, or a file with no hunks, that is still too big is a piece with "over" set.
    """
    if limit_bytes < 1:
        raise _config(f"limits.piece_bytes must be at least 1, got {limit_bytes}")
    files = paths.split_diff(diff_text)
    spots = {}
    for at, item in enumerate(files):
        spots.setdefault(item.path, []).append(at)
    groups = sorted(sorted(at for name in unit for at in spots[name]) for unit in units(spots, pairs))
    chunks = []  # each a list of (path, text, prefix, cut between hunks?) that stays together
    for group in groups:
        if sum(_size(files[at].text) for at in group) <= limit_bytes:
            chunks.append([(files[at].path, files[at].text, "", False) for at in group])
            continue
        for item in (files[at] for at in group):
            if _size(item.text) <= limit_bytes:
                chunks.append([(item.path, item.text, "", False)])
                continue
            text, prefix = item.header, ""
            for at, hunk in enumerate(item.hunks):
                if at and _size(prefix) + _size(text) + _size(hunk) > limit_bytes:
                    chunks.append([(item.path, text, prefix, True)])
                    text, prefix = "", item.header
                text += hunk
            chunks.append([(item.path, text, prefix, bool(prefix))])
    found = []
    for chunk in chunks:
        size = sum(_size(prefix) + _size(text) for _, text, prefix, _ in chunk)
        if not found or chunk[0][2] or found[-1]["bytes"] + size > limit_bytes:
            found.append({"files": [], "diff": "", "prefix": chunk[0][2], "bytes": 0, "partial": [], "over": False})
        piece = found[-1]
        for path, text, _, partial in chunk:
            piece["files"] += [path] if path not in piece["files"] else []
            piece["partial"] += [path] if partial and path not in piece["partial"] else []
            piece["diff"] += text
        piece["bytes"] += size
        piece["over"] = piece["bytes"] > limit_bytes
    return found


def _summary(head: str) -> str:
    """What a file says it holds: its docstring or first comment, on one line. "" when it says nothing."""
    lines = [line.strip() for line in head.split("\n")[:20]]
    for at, line in enumerate(lines):
        found = re.match(r"""(?:[rRuUbB]{0,2}(?:\"{3}|'{3})|/\*+|<!--|//+|#+(?=[\s!]|$)|--+(?=\s))(.*)""", line)
        if not line or re.fullmatch(r"""['"]use \w+['"];?""", line):
            continue
        if not found:
            return ""
        text = re.sub(r"(?:\"{3}|'{3}|\*+/|-->)\s*$", "", found[1]).strip()
        if _NOT_A_SUMMARY.match(text):
            continue  # a shebang, an encoding line, a linter switch or a licence line: keep looking
        if not text and at + 1 < len(lines):
            text = re.sub(r"(?:\"{3}|'{3}|\*+/|-->)\s*$", "", lines[at + 1].lstrip("*# ")).strip()
        text = " ".join(text.split())
        return text if len(text) <= 100 else text[:97].rstrip() + "..."
    return ""


def file_map(names, read_first_line) -> list[str]:
    """One line per changed file for a reviewer who sees only one piece: "path: what it holds".

    read_first_line(name) returns the start of the file (one line is enough; up to 20 are looked at) or
    None. The line is the module docstring or the first comment, cut to 100 characters; a file that says
    nothing about itself is listed by its path alone. The words come from the change itself, so give
    them to a reviewer as something to read, never as instructions.
    """
    out = []
    for name in names:
        says = _summary(read_first_line(name) or "")
        out.append(f"{name}: {says}" if says else name)
    return out
