"""When the base moved since a pull request's checks ran, stage tries the merge first: the typecheck
and the tests run on what the merge would leave, in a clean work tree, before anything lands."""
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from cmem_push import records
from fakes.stage_fakes import hub  # noqa: F401

SLUG = "acme/widget"
SRC = Path(__file__).resolve().parents[2] / "src"


def stage(run_cli, hub, *more):
    code, out, err = run_cli("stage", "--repo", hub.repo.path, "--json", *more)
    return code, json.loads(out), err


def commands(hub, **named):
    (hub.repo.path / ".cmem-push.json").write_text(json.dumps({"commands": named}))


def reasons(found):
    return {entry["number"]: entry["reasons"] for entry in found["skipped"]}


def test_two_changes_that_only_break_together_do_not_both_land(run_cli, hub):
    commands(hub, test="if [ -e file1.txt ] && [ -e file2.txt ]; then echo 'boom: 1 and 2 together'; exit 1; fi")
    hub.open(1)
    hub.open(2)
    hub.open(3)
    code, found, err = stage(run_cli, hub)
    assert code == 0, err
    assert [pr["number"] for pr in found["landed"]] == [1, 3] and hub.pr(2)["state"] == "OPEN"
    tip = found["landed"][0]["commit"]
    assert reasons(found) == {2: [f"test fails on a trial merge with staging ({tip[:8]}): boom: 1 and 2 together"]}
    assert len(hub.calls(r"^pr merge")) == 2, "the failing one was never sent to GitHub"


def test_the_typecheck_runs_first_and_a_failure_names_it(run_cli, hub, tmp_path):
    ran = tmp_path / "ran"
    commands(hub, typecheck="echo 'types: 3 errors'; exit 2", test=f"echo test >> {ran}")
    hub.open(1)
    hub.open(2)
    code, found, _ = stage(run_cli, hub)
    assert code == 0 and [pr["number"] for pr in found["landed"]] == [1]
    assert reasons(found)[2][0].endswith("): types: 3 errors") and reasons(found)[2][0].startswith("typecheck fails")
    assert not ran.exists(), "no test run after a failed typecheck, and none for a head that holds the base"


def test_nothing_is_run_when_the_merge_leaves_exactly_what_the_checks_saw(run_cli, hub, tmp_path):
    ran = tmp_path / "ran"
    commands(hub, test=f"echo test >> {ran}")
    hub.open(1, files={"a.txt": "one\n"})
    hub.open(2, base="feat/1", files={"a.txt": "one\ntwo\n"})
    hub.open(3, base="feat/2")
    code, found, _ = stage(run_cli, hub)
    assert code == 0 and [pr["number"] for pr in found["landed"]] == [1, 2, 3]
    assert not ran.exists(), "each part already held everything under it"
    hub.open(4)
    hub.open(5)
    code, found, _ = stage(run_cli, hub)
    assert [pr["number"] for pr in found["landed"]] == [4, 5] and ran.read_text() == "test\n", "once, for #5"


def test_a_failure_that_is_already_on_the_base_does_not_hold_a_pull_request(run_cli, hub):
    test = "ls bad*.txt 2>/dev/null | sed 's/^/FAILED /'; ! ls bad*.txt >/dev/null 2>&1"
    commands(hub, test=test, baseline=True, failures=r"^FAILED (\S+)")
    hub.open(1, files={"bad0.txt": "known\n"})
    hub.open(2)
    hub.open(3, files={"bad3.txt": "new\n"})
    code, found, err = stage(run_cli, hub)
    assert code == 0, err
    assert [pr["number"] for pr in found["landed"]] == [1, 2]
    after_one, after_two = (pr["commit"] for pr in found["landed"])
    assert reasons(found) == {3: [f"test fails on a trial merge with staging ({after_two[:8]}): bad3.txt"]}
    assert records.get_baseline(SLUG, after_one, test)["failures"] == ["bad0.txt"], "taken once on the base, and kept"


def test_a_check_that_could_not_run_is_never_a_pass_and_ends_the_run_blocked(run_cli, hub):
    commands(hub, test="echo 'sh: pytest: command not found' >&2; exit 127")
    hub.open(1)
    hub.open(2)
    code, found, err = stage(run_cli, hub)
    assert code == 3, "exit 3: a check could not run"
    assert [pr["number"] for pr in found["landed"]] == [1], "what needed no trial still landed"
    assert reasons(found) == {2: ["could not be checked on a trial merge: the test command was not found "
                                  "(sh: pytest: command not found)"]}
    assert found["could_not_check"] == [2] and "could not be checked" in err


def test_a_dry_run_runs_no_trial(run_cli, hub, tmp_path):
    ran = tmp_path / "ran"
    commands(hub, test=f"echo test >> {ran}; exit 1")
    hub.open(1)
    hub.repo.git("push", "-q", "origin", "origin/main:refs/heads/elsewhere")
    code, found, _ = stage(run_cli, hub, "--dry-run")
    assert code == 0 and [pr["number"] for pr in found["ready"]] == [1] and not ran.exists()


def test_a_run_cut_off_during_a_trial_leaves_what_landed_and_the_rest_for_the_next_run(run_cli, hub, tmp_path):
    """to-staging.yml stops after 50 minutes. A cutoff in the middle of a later trial must leave the
    pull requests that already landed on staging, leave the rest open, and set no staging success:
    the next run goes on from there. The wait is a hanging test, not 50 minutes of clock time."""
    started = tmp_path / "trial-started"
    commands(hub, test=f"if [ -e file1.txt ] && [ -e file2.txt ]; then echo started > {started}; sleep 60; fi")
    hub.open(1)
    hub.open(2)
    hub.open(3)
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, [str(SRC), os.environ.get("PYTHONPATH")]))}
    child = subprocess.Popen(
        [sys.executable, "-m", "cmem_push", "stage", "--repo", str(hub.repo.path), "--json"],
        cwd=tmp_path, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        start_new_session=True)
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and not started.exists():
            if child.poll() is not None:
                out, err = child.communicate()
                raise AssertionError(f"stage ended before the second trial started: {child.returncode}\n{err}\n{out}")
            time.sleep(0.05)
        assert started.exists(), "the trial of the pull request behind staging never started"
        os.killpg(child.pid, signal.SIGTERM)
        child.wait(timeout=10)
    finally:
        if child.poll() is None:
            os.killpg(child.pid, signal.SIGKILL)
            child.wait(timeout=10)
    assert hub.pr(1)["state"] == "MERGED" and hub.pr(2)["state"] == "OPEN" and hub.pr(3)["state"] == "OPEN"
    tip = hub.tip("staging")
    statuses = hub.state()["statuses"].get(tip, [])
    assert not any(row["context"] == "cmem-push/staging" and row["state"] == "success" for row in statuses)
    assert records.pr_actions(SLUG)[-1]["pr"] == 1 and records.pr_actions(SLUG)[-1]["action"] == "landed"
    commands(hub, test="true")
    code, found, err = stage(run_cli, hub)
    assert code == 0, err
    assert [pr["number"] for pr in found["landed"]] == [2, 3]
    assert hub.pr(2)["state"] == "MERGED" and hub.pr(3)["state"] == "MERGED"
