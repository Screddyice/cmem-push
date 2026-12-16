"""The diff gates: every rule about a change that a script can check, before any test or model runs.

    change = gates.read(cfg, repo, merge_base, head)
    report = gates.run(cfg, change, author=login)
    report.gates["size"]        # that gate's failures; an empty list is a pass

read() takes the change once (names, diff, size). run() checks it against the repo's settings and
returns one report: `blocking` holds every failure, each naming its rule, `gates` holds them by gate,
and `sections` says the size and lists the flagged and protected files. The gates are the size limits,
the path rules, the README rule, the repo's own patterns, the secret pattern and debug residue.
A protected file is a warning here and not a failure, because an owner can still approve the pull
request; `stage` decides.
"""
import contextlib
from dataclasses import dataclass

from . import CmemError, paths, secrets
from .report import Report

GATES = ("size", "paths", "readme", "patterns", "secrets", "debug")
_JS = ["**/*." + ext for ext in ("js", "jsx", "ts", "tsx", "mjs", "cjs", "mts", "cts")]
# Debug residue: what was typed to look at a problem and should not land. Each rule reads added lines
# in its own language's files only, and wants the statement itself, so prose that names one is fine.
DEBUG = (
    {"name": "python debugger", "paths": ["**/*.py"],
     "pattern": r"^\s*(?:import\s+i?pdb\b|from\s+i?pdb\s+import\b|breakpoint\(\)|i?pdb\.set_trace\(\))"},
    {"name": "debugger statement", "paths": _JS, "pattern": r"^\s*debugger\s*;?\s*$"},
    {"name": "focused test", "paths": _JS, "pattern": r"\b(?:describe|it|test)\.only\s*\(|^\s*(?:fdescribe|fit)\s*\("},
    {"name": "ruby debugger", "paths": ["**/*.rb"], "pattern": r"^\s*(?:binding\.pry|byebug)\b"},
    {"name": "dbg! macro", "paths": ["**/*.rs"], "pattern": r"\bdbg!\s*\("},
    {"name": "conflict marker", "pattern": r"^(?:<{7}|>{7}|\|{7}) \S"},
)


@dataclass(frozen=True)
class Change:
    """One change, read once. names holds every changed path, and the old name of a renamed file."""
    base: str
    head: str
    names: tuple
    diff: str
    size: paths.Size


class GateReport(Report):
    """A Report that also holds each gate's failures by gate name, in the order of GATES."""

    def __init__(self, *args, gates: dict | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self.gates: dict = {} if gates is None else gates

    def to_dict(self) -> dict:
        return {**super().to_dict(), "gates": {name: list(failures) for name, failures in self.gates.items()}}


def _globs(entries) -> list[str]:
    return [entry if isinstance(entry, str) else entry["glob"] for entry in entries]


def read(cfg, repo, base: str, head: str) -> Change:
    """The change from base to head. Pass the merge base as base, to see what a pull request shows."""
    diff = paths.diff(repo, base, head)
    names = dict.fromkeys(name for item in paths.split_diff(diff) for name in (item.path, item.old_path))
    left_out = [*_globs(cfg.paths.generated), *cfg.limits.exclude]
    return Change(base, head, tuple(names), diff, paths.measure(repo, base, head, exclude=left_out))


def _size(cfg, change, report) -> list[str]:
    size, limits = change.size, cfg.limits
    said = (f"{size.bytes:,} bytes in {size.files:,} files (limits: {limits.diff_bytes:,} bytes, "
            f"{limits.files:,} files).")
    if size.left_out:
        said += " Left out: " + ", ".join(f"{path} ({why})" for path, why in size.left_out.items()) + "."
    report.sections["size"] = said
    return paths.size_gate(size, limits.diff_bytes, limits.files)


def _paths(cfg, change, report, author, approved) -> list[str]:
    rules = cfg.paths
    report.warnings += paths.protected_gate(change.names, rules.protected, author, approved)
    found = paths.groups(change.names, protected=rules.protected, flagged=rules.flagged)
    for group in ("protected", "flagged"):
        if found[group]:
            report.sections[group] = "\n".join(f"- {hit['path']}: {hit['why'] or hit['glob']}" for hit in found[group])
    return paths.forbidden_gate(change.names, rules.forbidden, rules.generated)


def _patterns(cfg, change) -> list[str]:
    return [f"pattern rule (gates.patterns): \"{hit['name']}\" does not allow {hit['path']}:{hit['line']}: "
            f"{hit['text'].strip()[:80]}" for hit in paths.pattern_hits(change.diff, cfg.gates.patterns)]


def _secrets(change, report) -> list[str]:
    """The one secret pattern, on the whole diff. The matching text is never repeated: the report goes
    into a pull request and the ledger. A secret in a line the change removes or leaves alone cannot be
    taken out by this change, so it is a warning: no reviewer is sent such a diff."""
    failures = []
    for item in paths.split_diff(change.diff) if secrets.has_secret(change.diff) else []:
        if not secrets.has_secret(item.text):
            continue
        added = [number for _, number, text in paths.added_lines(item.text) if secrets.has_secret(text)]
        failures += [f"secret pattern (secrets.py): {item.path}:{number} adds what looks like a key or token. Take "
                     "it out of the change and rotate it. It is not shown here." for number in added]
        if not added:
            report.warnings.append(f"secret pattern (secrets.py): {item.path} shows what looks like a key or token "
                                   "in a line this change removes or leaves alone. Rotate it. `review` sends no "
                                   "such diff to a model, so a person has to review this change.")
    return failures


def _debug(cfg, change) -> list[str]:
    wanted = cfg.gates.get("debug", True)  # not a key config.py knows, so its type is checked here
    if not isinstance(wanted, bool):
        raise CmemError('"gates.debug" must be true or false', exit_code=2)
    return [f"debug residue (gates.debug): {hit['name']} at {hit['path']}:{hit['line']}. Take it out before "
            "the change is reviewed." for hit in (paths.pattern_hits(change.diff, DEBUG) if wanted else [])]


def run(cfg, change: Change, author: str = "", approved: bool = False, each=None) -> GateReport:
    """Check the change against every gate and return the report. Nothing stops at the first failure.

    author is the login the change belongs to and approved says whether its pull request was approved;
    both only matter for paths.protected. each(name) may return a context manager that times one gate
    (steps.step does); its fail(why) is called when that gate fails.
    """
    report = GateReport()
    checks = {
        "size": lambda: _size(cfg, change, report),
        "paths": lambda: _paths(cfg, change, report, author, approved),
        "readme": lambda: paths.readme_gate(change.names, cfg.gates.readme),
        "patterns": lambda: _patterns(cfg, change),
        "secrets": lambda: _secrets(change, report),
        "debug": lambda: _debug(cfg, change),
    }
    for name in GATES:
        with (each(name) if each else contextlib.nullcontext()) as step:
            failures = report.gates[name] = checks[name]()
            if failures and step is not None:
                step.fail(f"{len(failures)} failure" + "s" * (len(failures) > 1))
        report.blocking += failures
    return report
