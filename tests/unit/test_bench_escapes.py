from datetime import datetime, timedelta, timezone

import pytest

from cmem_push import CmemError, benchescapes

T0 = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


def commit(sha, days, subject, files=(), body=""):
    return {"sha": sha, "at": T0 + timedelta(days=days), "subject": subject, "body": body, "files": list(files)}


def test_a_merged_pr_is_read_from_a_squash_subject_or_a_merge_commit():
    log = [commit("a1", 0, "Add invoice notes (#12)", ["app/notes.py"]),
           commit("a2", 1, "Merge pull request #13 from acme/feat-x", ["app/x.py"]),
           commit("a3", 2, "chore: bump version", ["pyproject.toml"]),
           commit("a4", 3, "Mention (#14) in the middle of a subject", ["a.py"])]
    assert [(m["pr"], m["sha"]) for m in benchescapes.merged(log)] == [(12, "a1"), (13, "a2")]


def test_a_revert_is_found_by_the_commit_it_names_or_by_its_quoted_subject():
    log = [commit("a1", 0, "Add invoice notes (#12)", ["app/notes.py"]),
           commit("b1", 0, "Add export (#13)", ["app/export.py"]),
           commit("c1", 0, "Tidy imports (#15)", ["app/tidy.py"]),
           commit("a9", 20, 'Revert "Add invoice notes (#12)" (#20)', ["app/notes.py"]),
           commit("b9", 2, "Back out the export", ["app/export.py"], body="This reverts commit b1.")]
    found = benchescapes.escapes(log, days=7)
    assert [(e["pr"], e["kind"], e["by"], e["days"]) for e in found["escaped"]] == [
        (12, "reverted", "a9", 20.0), (13, "reverted", "b9", 2.0)]
    assert found["merged"] == 4 and found["heuristic"] is True and found["escape_days"] == 7, "the revert is a PR too"


def test_a_fix_within_the_window_that_touches_the_same_code_is_an_escape():
    log = [commit("a1", 0, "Add invoice notes (#12)", ["app/notes.py", "README.md", "uv.lock"]),
           commit("f1", 3, "fix: notes crash on empty body (#16)", ["app/notes.py", "tests/test_notes.py"]),
           commit("b1", 0, "Add export (#13)", ["app/export.py", "README.md"]),
           commit("f2", 3, "fix(export): typo in the docs (#17)", ["README.md", "uv.lock"]),
           commit("c1", 0, "Add billing (#14)", ["app/billing.py"]),
           commit("f3", 8, "Fix billing rounding (#18)", ["app/billing.py"]),
           commit("d1", 0, "Add search (#15)", ["app/search.py"]),
           commit("f4", 2, "feat: search filters (#19)", ["app/search.py"])]
    found = benchescapes.escapes(log, days=7)
    assert [(e["pr"], e["kind"], e["by"], e["files"]) for e in found["escaped"]] == [
        (12, "fixed", "f1", ["app/notes.py"])], "docs and lockfiles are shared by every PR and a late fix is not counted"
    assert found["merged"] == 8 and found["share"] == 1 / 8


def test_a_pr_is_counted_once_and_a_fix_does_not_escape_from_itself():
    log = [commit("a1", 0, "Add notes (#12)", ["app/notes.py"]),
           commit("f1", 1, "fix: notes one (#16)", ["app/notes.py"]),
           commit("f2", 2, "hotfix: notes two (#17)", ["app/notes.py"]),
           commit("r1", 3, 'Revert "Add notes (#12)"', ["app/notes.py"])]
    found = benchescapes.escapes(log, days=7)
    assert [(e["pr"], e["kind"], e["by"]) for e in found["escaped"]] == [(12, "reverted", "r1"), (16, "fixed", "f2")]
    assert benchescapes.escapes([], days=7) == {"heuristic": True, "escape_days": 7, "merged": 0, "escaped": [],
                                                "share": None}


def test_the_git_log_is_parsed_into_commits_with_their_files():
    text = ("\x01a1\x001764590400\x00Add notes (#12)\x00Body line.\n\nThis reverts commit zz.\n\x02\n\n"
            "app/notes.py\nREADME.md\n\x01b2\x001764676800\x00Merge pull request #13 from x\x00\x02\n")
    first, second = benchescapes.parse(text)
    assert first == {"sha": "a1", "at": datetime(2025, 12, 1, 12, 0, tzinfo=timezone.utc), "subject": "Add notes (#12)",
                     "body": "Body line.\n\nThis reverts commit zz.\n", "files": ["app/notes.py", "README.md"]}
    assert second["files"] == [] and second["subject"] == "Merge pull request #13 from x"
    assert benchescapes.parse("") == []
    with pytest.raises(CmemError, match="git log") as stop:
        benchescapes.parse("\x01only-a-sha\x02")
    assert stop.value.exit_code == 3
