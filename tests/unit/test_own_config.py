"""This repo's own .cmem-push.json: the settings the tool runs itself with."""
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

from cmem_push import calibration, config

OWN = json.loads((Path(__file__).resolve().parents[2] / config.FILE).read_text(encoding="utf-8"))


def test_ci_is_trusted_for_its_own_statuses_so_the_daily_promotion_can_run():
    assert OWN["stage"]["ci_account"] == "github-actions[bot]"


def test_stage_can_start_this_repos_ci_on_what_it_lands():
    name = OWN["stage"]["ci_workflow"]
    text = (Path(__file__).resolve().parents[2] / ".github" / "workflows" / name).read_text(encoding="utf-8")
    assert "\n  workflow_dispatch:" in text and "pytest" in text
    group = text.split("\nconcurrency:\n", 1)[1].splitlines()[0]
    assert "github.event_name" in group, "a run started beside a push's own would cancel it, and cancelled reads as red"


def test_the_pass_mark_compares_a_measured_probability():
    points = OWN["review"]["calibration"]
    assert points and calibration.check(points) is None
    marks = {"threshold": OWN["review"].get("threshold", config.DEFAULTS["review"]["threshold"]), "calibration": points}
    assert calibration.passes(marks, 0.62), "a score like a clean approval's passes"
    assert not calibration.passes(marks, 0.03), "a score like a blocked change's gets another review"


def test_six_pieces_of_a_big_diff_are_reviewed_at_the_same_time():
    assert OWN["review"]["lanes"] == 6


def test_the_tool_and_the_push_guard_allow_the_same_size():
    """With a lower limit here, `review` splits a pull request that the guard let through (#134)."""
    text = (Path(__file__).resolve().parents[2] / ".github" / "pr-guard.env").read_text(encoding="utf-8")
    guard = dict(line.split("=", 1) for line in text.splitlines() if "=" in line and not line.startswith("#"))
    own = {**config.DEFAULTS["limits"], **OWN.get("limits", {})}
    assert {"diff_bytes": own["diff_bytes"], "files": own["files"]} == {
        "diff_bytes": int(guard["PR_GUARD_MAX_BYTES"]), "files": int(guard["PR_GUARD_MAX_FILES"])}


def test_pr_runs_the_end_to_end_tests_once():
    """`test` is the whole suite, end-to-end tests included, so a separate `e2e` command would run them a
    second time on every `pr`. The whole suite stays in `test` because the trial merge in `stage`, the
    proof's fallback and `resolve` run `test` alone, and each of them must still run the e2e tests."""
    assert OWN["commands"]["test"] == "python3 -m pytest -q"
    assert OWN["commands"]["e2e"] == ""
    root = Path(__file__).resolve().parents[2]
    command = shlex.split(OWN["commands"]["test"])[1:] + ["--collect-only", "-p", "no:cacheprovider"]
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, sys.path))}  # HOME is a temp folder: no user site
    ran = subprocess.run([sys.executable, *command], cwd=root, env=env, capture_output=True, text=True, timeout=120)
    assert ran.returncode == 0, ran.stdout[-2000:] + ran.stderr[-2000:]
    listed = ran.stdout
    assert any(line.startswith("tests/e2e/") for line in listed.splitlines()), "`test` no longer collects tests/e2e"


def test_a_proof_runs_only_the_test_files_it_added():
    assert OWN["commands"]["proof"] == "python3 -m pytest -q {files}"


def test_the_trial_merge_runs_the_suite_in_the_same_four_parts_as_ci():
    assert OWN["stage"]["test_parts"] == 4
    assert OWN["commands"]["test_split"] == "python3 tests/ci_parts.py {part} {parts}"


def test_a_proof_confirms_only_on_a_test_pytest_names_as_failed():
    """pytest -q ends with one FAILED line per failing test. A file it cannot collect is an ERROR line, and a
    proof whose new file never ran must not confirm a finding, so that line names no failed test."""
    import re
    found = re.compile(OWN["commands"]["failures"], re.M)
    said = ("FAILED tests/unit/test_x.py::test_a - assert 1 == 2\n"
            "FAILED tests/unit/test_x.py::test_b[a b] - assert 0\n"
            "FAILED tests/unit/test_x.py::test_c\n"
            "ERROR tests/unit/test_y.py - SyntaxError: invalid syntax\n")
    assert [hit[1] for hit in found.finditer(said)] == [
        "tests/unit/test_x.py::test_a", "tests/unit/test_x.py::test_b[a b]", "tests/unit/test_x.py::test_c"]
