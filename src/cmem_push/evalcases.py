"""The labelled cases `eval` runs the reviewers on: evals/<suite>/cases/<id>/ with meta.json and change.diff.

    cases = select(load(folder(repo)), glob, limit)

A repo that carries its own evals/<suite>/cases uses them; any other repo gets the set that ships
beside this code. The format is in evals/review/README.md. A case that breaks it is a config error
(exit 2) that names the case; no cases at all is blocked (exit 3), because nothing could be measured.
"""
import fnmatch
import json
from dataclasses import dataclass
from pathlib import Path

from . import CmemError
from .secrets import has_secret

SHIPPED = Path(__file__).resolve().parents[2] / "evals"  # beside src/ in a checkout and in an installed channel
LABELS = ("defect", "clean")
SEVERITIES = ("blocking", "minor")


@dataclass(frozen=True)
class Case:
    id: str
    title: str
    description: str
    label: str                 # defect or clean
    category: str
    severity: str              # blocking or minor; it only means something on a defect
    defect: str                # the answer key: one sentence on what is wrong. Empty on a clean case
    evidence: tuple[str, ...]  # lowercase phrases a finding that caught the defect very likely holds
    trap: str
    diff: str


def folder(repo, suite: str = "review") -> Path:
    """Where the suite's cases are: the repo's own when it has them, else the shipped set."""
    own = Path(repo) / "evals" / suite / "cases" if repo else None
    return own if own is not None and own.is_dir() else SHIPPED / suite / "cases"


def load(cases_dir) -> list[Case]:
    """Every case in the folder, in id order."""
    cases_dir = Path(cases_dir)
    if not cases_dir.is_dir():
        raise CmemError(f"no cases folder at {cases_dir}")
    found = [_read(path) for path in sorted(cases_dir.iterdir()) if path.is_dir() and not path.name.startswith(".")]
    if not found:
        raise CmemError(f"{cases_dir} holds no cases")
    return found


def select(cases, glob=None, limit=None) -> list[Case]:
    """The cases whose id matches glob, cut to limit. A cut takes a defect, then a clean case, then a
    defect again, each in id order, so that a small run still measures both."""
    chosen = [case for case in cases if glob is None or fnmatch.fnmatchcase(case.id, glob)]
    if not chosen:
        raise CmemError(f"--cases {glob!r} matches no case", exit_code=2)
    if limit is None:
        return chosen
    if limit < 1:
        raise CmemError("--limit must be 1 or more", exit_code=2)
    kinds = [[case for case in chosen if case.label == label] for label in LABELS]
    turns = [case for at in range(len(chosen)) for kind in kinds for case in kind[at:at + 1]]
    return turns[:limit]


def _read(path: Path) -> Case:
    def bad(why: str) -> CmemError:
        return CmemError(f"eval case {path.name}: {why} ({path})", exit_code=2)

    try:
        meta = json.loads((path / "meta.json").read_text(encoding="utf-8"))
        diff = (path / "change.diff").read_text(encoding="utf-8")
    except OSError as exc:
        raise bad(f"cannot read {Path(exc.filename or '').name or 'its files'}") from None
    except ValueError as exc:
        raise bad(f"meta.json is not JSON ({exc})") from None
    if not isinstance(meta, dict):
        raise bad("meta.json must be a JSON object")
    text = {key: meta.get(key) for key in ("id", "title", "description", "label", "category", "severity",
                                           "defect", "trap")}
    for key, value in text.items():
        if not isinstance(value, str):
            raise bad(f'"{key}" must be a string')
    evidence = meta.get("evidence")
    if not isinstance(evidence, list) or not all(isinstance(phrase, str) and phrase.strip() for phrase in evidence):
        raise bad('"evidence" must be a list of phrases')
    if text["id"] != path.name:
        raise bad(f'its "id" is {text["id"]!r}, not the folder name')
    if text["label"] not in LABELS or text["severity"] not in SEVERITIES:
        raise bad(f'"label" must be one of {", ".join(LABELS)} and "severity" one of {", ".join(SEVERITIES)}')
    if not text["title"].strip() or not text["category"].strip():
        raise bad('"title" and "category" must not be empty')
    if any(phrase != phrase.lower() for phrase in evidence):
        raise bad('every "evidence" phrase must be lowercase, because findings are matched in lowercase')
    if text["label"] == "defect" and not (text["defect"].strip() and evidence):
        raise bad('a defect case needs its "defect" sentence and at least one "evidence" phrase')
    if text["label"] == "clean" and (text["defect"].strip() or evidence):
        raise bad('a clean case must leave "defect" and "evidence" empty')
    if not diff.startswith("diff --git "):
        raise bad("change.diff must be a git-format diff")
    if has_secret(diff) or has_secret(json.dumps(meta)):
        raise bad("it matches a secret pattern, and such text is never sent to a model")
    return Case(evidence=tuple(evidence), diff=diff, **text)
