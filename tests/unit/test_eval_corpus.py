"""Keeps the review benchmark cases in evals/review/cases valid.

Each case is a small pull request whose truth is known: a defect or a clean change.
These checks make sure every case is well formed, its diff applies, and nothing in it
gives the answer away or looks like a real secret.
"""

import json
import re
import shutil
import subprocess
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CASES = ROOT / "evals" / "review" / "cases"

KEYS = {
    "id", "title", "description", "label", "category", "language",
    "files", "defect", "evidence", "trap", "severity",
}
DEFECT_CATEGORIES = [
    "tenant-scope", "failure-as-empty", "hardcoded-fallback", "test-proves-nothing",
    "unguarded-path", "migration-unsafe", "logic-edge", "description-mismatch",
]
CLEAN_CATEGORIES = [
    "refactor-move", "reraise-except", "helper-tenant-filter", "documented-empty-default",
    "additive-migration", "fake-external-api", "dead-code-removal", "bounded-retry",
]
# The size of the set. Raise these when cases are added.
DEFECTS_PER_CATEGORY = 1
CLEAN_CATEGORIES_PRESENT = CLEAN_CATEGORIES[:4]
EXPECTED_DEFECTS = DEFECTS_PER_CATEGORY * len(DEFECT_CATEGORIES)
EXPECTED_CASES = EXPECTED_DEFECTS + len(CLEAN_CATEGORIES_PRESENT)
LANGUAGES = {"python", "typescript", "sql", "shell", "yaml"}
SEVERITIES = {"blocking", "minor"}
KEBAB = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
MAX_DIFF_CHARS = 6000
SECRET_PATTERNS = [
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"xox[abprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
]


def case_dirs():
    if not CASES.is_dir():
        return []
    return sorted(p for p in CASES.iterdir() if p.is_dir())


def load_meta(case):
    return json.loads((case / "meta.json").read_text())


def diff_paths(diff_text):
    paths = []
    for line in diff_text.splitlines():
        m = re.match(r"^diff --git a/(\S+) b/(\S+)$", line)
        if m:
            paths.append(m.group(2))
    return paths


def test_corpus_has_expected_shape():
    cases = case_dirs()
    assert len(cases) == EXPECTED_CASES, f"expected {EXPECTED_CASES} cases, found {len(cases)}"
    metas = [load_meta(c) for c in cases]
    labels = Counter(m["label"] for m in metas)
    assert labels == {"defect": EXPECTED_DEFECTS, "clean": len(CLEAN_CATEGORIES_PRESENT)}, labels
    defect_cats = Counter(m["category"] for m in metas if m["label"] == "defect")
    assert defect_cats == {c: DEFECTS_PER_CATEGORY for c in DEFECT_CATEGORIES}, defect_cats
    clean_cats = Counter(m["category"] for m in metas if m["label"] == "clean")
    assert clean_cats == {c: 1 for c in CLEAN_CATEGORIES_PRESENT}, clean_cats
    ids = [m["id"] for m in metas]
    assert len(ids) == len(set(ids)), "case ids must be unique"


@pytest.mark.parametrize("case", case_dirs(), ids=lambda p: p.name)
def test_meta_is_well_formed(case):
    meta = load_meta(case)
    assert set(meta) == KEYS, f"keys differ: {set(meta) ^ KEYS}"
    assert meta["id"] == case.name
    assert KEBAB.match(meta["id"])
    for key in ("title", "description", "category", "defect", "trap"):
        assert isinstance(meta[key], str)
    assert meta["title"].strip() and meta["description"].strip()
    assert meta["label"] in {"defect", "clean"}
    assert meta["language"] in LANGUAGES
    assert meta["severity"] in SEVERITIES
    assert isinstance(meta["files"], list) and meta["files"]
    assert all(isinstance(f, str) and f for f in meta["files"])
    assert isinstance(meta["evidence"], list)
    if meta["label"] == "defect":
        assert meta["category"] in DEFECT_CATEGORIES
        assert meta["defect"].strip(), "defect case needs a defect sentence"
        assert 2 <= len(meta["evidence"]) <= 4
        assert all(isinstance(e, str) and e.strip() and e == e.lower() for e in meta["evidence"])
        assert meta["trap"] == ""
    else:
        assert meta["category"] in CLEAN_CATEGORIES
        assert meta["trap"].strip(), "clean case needs a trap sentence"
        assert meta["defect"] == ""
        assert meta["evidence"] == []


@pytest.mark.parametrize("case", case_dirs(), ids=lambda p: p.name)
def test_defect_is_not_given_away(case):
    meta = load_meta(case)
    if meta["label"] != "defect":
        return
    visible = (meta["title"] + "\n" + meta["description"]).lower()
    for phrase in meta["evidence"]:
        assert phrase not in visible, f"evidence {phrase!r} appears in the title or description"


@pytest.mark.parametrize("case", case_dirs(), ids=lambda p: p.name)
def test_diff_matches_files_and_size(case):
    meta = load_meta(case)
    diff = (case / "change.diff").read_text()
    assert diff.startswith("diff --git"), "change.diff must be a git-format diff"
    assert len(diff) < MAX_DIFF_CHARS, f"diff is {len(diff)} characters"
    assert sorted(diff_paths(diff)) == sorted(meta["files"])
    before = case / "before"
    for rel in meta["files"]:
        added = f"--- /dev/null\n+++ b/{rel}\n" in diff
        assert (before / rel).is_file() != added, f"{rel}: before/ copy must exist unless the diff adds it"


@pytest.mark.parametrize("case", case_dirs(), ids=lambda p: p.name)
def test_diff_applies_cleanly(case, tmp_path):
    work = tmp_path / "repo"
    work.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=work, check=True)
    before = case / "before"
    if before.is_dir():
        shutil.copytree(before, work, dirs_exist_ok=True)
    diff = case / "change.diff"
    check = subprocess.run(["git", "apply", "--check", str(diff)], cwd=work, capture_output=True, text=True)
    assert check.returncode == 0, check.stderr
    applied = subprocess.run(["git", "apply", str(diff)], cwd=work, capture_output=True, text=True)
    assert applied.returncode == 0, applied.stderr


@pytest.mark.parametrize("case", case_dirs(), ids=lambda p: p.name)
def test_no_real_looking_secrets(case):
    for path in case.rglob("*"):
        if path.is_file():
            text = path.read_text(errors="replace")
            for pattern in SECRET_PATTERNS:
                assert not pattern.search(text), f"{path.relative_to(case)} matches {pattern.pattern}"


def test_retry_after_case_has_only_its_labelled_defect(tmp_path):
    """The case's one known answer is that its tests prove nothing. The change itself must
    work, or a reviewer who reports a real crash in it is scored as a false alarm."""
    case = CASES / "test-proves-nothing-retry-after"
    work = tmp_path / "repo"
    shutil.copytree(case / "before", work)
    subprocess.run(["git", "init", "-q"], cwd=work, check=True)
    subprocess.run(["git", "apply", str(case / "change.diff")], cwd=work, check=True)
    probe = (
        "from datetime import datetime, timezone\n"
        "from app.http.retry import parse_retry_after\n"
        "now = datetime(2030, 1, 1, tzinfo=timezone.utc)\n"
        "print(parse_retry_after('Tue, 01 Jan 2030 00:01:00 GMT', now=now))\n"
        "print(parse_retry_after('Tue, 01 Jan 2030 00:01:00', now=now))\n"
        "print(parse_retry_after('Tue, 01 Jan 2030 00:01:00 -0000', now=now))\n"
    )
    import sys
    result = subprocess.run([sys.executable, "-I", "-c", "import sys; sys.path.insert(0, '.')\n" + probe],
                            cwd=work, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["60", "60", "60"]
