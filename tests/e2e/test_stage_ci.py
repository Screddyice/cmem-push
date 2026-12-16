"""GitHub starts no CI for a merge made with a workflow's own token, and promote refuses a commit without
checks: stage starts the CI workflow on a base tip that has no run of it."""
import json

from fakes.stage_fakes import hub  # noqa: F401


def stage(run_cli, hub, *more):
    code, out, err = run_cli("stage", "--repo", hub.repo.path, "--json", *more)
    return code, json.loads(out), err


def ci(hub, name="ci.yml"):
    (hub.repo.path / ".cmem-push.json").write_text(json.dumps({"stage": {"ci_workflow": name}}))


def started(hub):
    return hub.calls(r"/actions/workflows/ci\.yml/dispatches --method POST -f ref=staging$")


def test_a_landing_without_a_ci_run_gets_one_and_only_one(run_cli, hub):
    ci(hub)
    hub.open(1)
    code, found, err = stage(run_cli, hub)
    tip = hub.tip("staging")
    assert code == 0 and found["ci"] == {"workflow": "ci.yml", "sha": tip, "state": "started", "why": ""}, err
    assert f"asked GitHub to start ci.yml on staging: {tip[:8]} had no run of it" in err and len(started(hub)) == 1
    code, found, _ = stage(run_cli, hub)
    assert code == 0 and found["ci"] is None and len(started(hub)) == 1


def test_a_start_github_refuses_ends_the_run_red_and_the_next_run_tries_again(run_cli, hub):
    ci(hub)
    hub.status(hub.tip("staging"), "cmem-push/staging")
    hub.set(fail=[{"match": "/dispatches", "stderr": "gh: Resource not accessible by integration (HTTP 403)", "times": 1}])
    code, found, err = stage(run_cli, hub)
    assert code == 3 and found["ci"]["state"] == "failed" and "HTTP 403" in found["ci"]["why"]
    assert f"CI was not started on {hub.tip('staging')[:8]}" in err
    asked = len(hub.calls(r"/actions/runs\?head_sha="))
    assert asked == 3, "a push just before the run may have started CI that GitHub does not list yet"
    code, found, _ = stage(run_cli, hub)
    assert code == 0 and found["ci"]["state"] == "started" and len(started(hub)) == 2


def test_a_landing_whose_push_started_ci_gets_no_second_run(run_cli, hub):
    ci(hub)
    hub.set(push_starts="ci.yml")
    hub.open(1)
    code, found, err = stage(run_cli, hub)
    assert code == 0 and found["ci"]["state"] == "has a run" and started(hub) == []
    assert f"ci.yml has a run on {hub.tip('staging')[:8]}" in err


def test_without_the_setting_the_run_says_ci_was_not_looked_at_and_starts_nothing(run_cli, hub):
    hub.open(1)
    code, found, err = stage(run_cli, hub)
    assert code == 0 and found["ci"]["state"] == "not checked" and "stage.ci_workflow is not set" in err
    assert hub.calls(r"/actions/") == []
    code, found, _ = stage(run_cli, hub)
    assert code == 0 and found["ci"] is None, "nothing landed, so there is nothing to say"


def test_a_dry_run_starts_no_ci(run_cli, hub):
    ci(hub)
    code, found, _ = stage(run_cli, hub, "--dry-run")
    assert code == 0 and found["ci"] is None and started(hub) == []
