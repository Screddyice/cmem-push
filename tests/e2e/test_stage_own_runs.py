"""The hourly run must not stop itself: its own failed run is no red check of the base, and a pull
request GitHub lets no workflow token merge is skipped with the reason."""
import json

from fakes.stage_fakes import GREEN, RED, hub, preflight  # noqa: F401

from test_promote_gates import promote

REFUSED = ("GraphQL: refusing to allow a GitHub App to create or update workflow `.github/workflows/ci.yml` without "
           "`workflows` permission (mergePullRequest)")


def stage(run_cli, hub, *more):
    code, out, err = run_cli("stage", "--repo", hub.repo.path, "--json", *more)
    return code, json.loads(out), err


def test_its_own_failed_run_does_not_make_the_base_red_and_ci_failing_beside_it_does(run_cli, hub):
    tip = hub.tip("staging")
    hub.checks(tip, GREEN)
    hub.actions(tip, "to-staging.yml")
    hub.actions(tip, "staging-to-production.yml", job="promote")
    hub.open(1)
    code, found, err = stage(run_cli, hub)
    assert code == 0 and found["red"] is None and [pr["number"] for pr in found["landed"]] == [1], err

    tip = hub.tip("staging")
    hub.checks(tip, RED)
    hub.actions(tip, "to-staging.yml")
    hub.open(2)
    code, found, _ = stage(run_cli, hub)
    assert code == 1 and found["red"]["checks"] == ["tests"] and found["landed"] == []


def test_a_pull_request_whose_only_check_is_the_tools_own_run_does_not_land(run_cli, hub):
    sha = hub.open(1, checks=[])
    hub.actions(sha, "to-staging.yml", "workflow_dispatch", "success")
    code, found, _ = stage(run_cli, hub)
    assert code == 0 and found["landed"] == []
    assert found["skipped"][0]["reasons"] == [f"has no checks on {sha[:8]}"]


def test_promote_refuses_a_commit_whose_only_check_is_the_tools_own_run(run_cli, hub, preflight):
    hub.open(1)
    stage(run_cli, hub)
    tip, before = hub.tip("staging"), hub.tip("main")
    hub.status(tip, "cmem-push/staging", "success", "boss")
    hub.checks(tip, [])
    hub.actions(tip, "staging-to-production.yml", conclusion="success", job="promote")
    code, _, err = promote(run_cli, hub)
    assert code == 1 and f"has no checks on {tip[:8]}" in err and hub.tip("main") == before
    hub.checks(tip, GREEN)
    hub.actions(tip, "staging-to-production.yml", job="promote")
    code, _, err = promote(run_cli, hub)
    assert code == 0 and hub.tip("main") == tip, err


def test_a_merge_refused_over_workflow_files_is_skipped_by_name_and_the_rest_lands(run_cli, hub):
    hub.open(1, files={".github/workflows/ci.yml": "name: ci\n"})
    hub.open(2)
    hub.set(fail=[{"match": "^pr merge 1 ", "stderr": REFUSED}])
    code, found, err = stage(run_cli, hub)
    assert code == 0 and [pr["number"] for pr in found["landed"]] == [2], err
    (reason,) = found["skipped"][0]["reasons"]
    assert reason.startswith("it changes workflow files, and GitHub does not let the token this run uses merge that")
    assert ".github/workflows/ci.yml" in reason and "a person has to merge it" in reason
