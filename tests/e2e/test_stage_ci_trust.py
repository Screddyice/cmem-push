"""stage.ci_account through the real CLI: the hourly workflow's own staging status lets promote go on
unattended, and a review status from that account still never lands anything."""
import json

from fakes.stage_fakes import hub, preflight  # noqa: F401

CI = "github-actions[bot]"


def run(run_cli, hub, command, *more, env=None):
    code, out, err = run_cli(command, "--repo", hub.repo.path, "--json", *more, env=env)
    return code, json.loads(out), err


def ci_account(hub, account=CI):
    (hub.repo.path / ".cmem-push.json").write_text(json.dumps({"stage": {"ci_account": account}}))


def staged(hub):
    hub.repo.git("checkout", "-q", "-B", "work", "origin/staging")
    sha = hub.repo.commit("feature.txt", "new\n", "a staged change")
    hub.repo.git("push", "-q", "origin", "work:staging")
    hub.repo.git("checkout", "-q", "main")
    hub.status(sha, "cmem-push/staging", "success", CI)
    return sha


def test_promote_trusts_the_staging_status_ci_set_once_the_ci_account_is_named(run_cli, hub, preflight):
    sha = staged(hub)
    code, found, _ = run(run_cli, hub, "promote", env={"GITHUB_EVENT_NAME": "schedule"})
    assert code == 1 and found["refused"] == [
        f"the cmem-push/staging status is from {CI}, who is neither an admin nor a trusted reviewer"]
    ci_account(hub)
    code, found, err = run(run_cli, hub, "promote", env={"GITHUB_EVENT_NAME": "schedule"})
    assert code == 0, err
    assert hub.tip("main") == sha and found["refused"] == []


def test_a_review_status_from_the_ci_account_lands_nothing(run_cli, hub):
    ci_account(hub)
    sha = hub.open(1, review=("success", CI))
    code, found, _ = run(run_cli, hub, "stage")
    assert code == 0 and found["landed"] == [] and hub.calls(r"^pr merge") == []
    assert found["skipped"][0]["reasons"] == [f"the cmem-push/review status is from {CI}, who is neither an admin "
                                              "nor a trusted reviewer"]
    assert hub.pr(1)["state"] == "OPEN" and sha


def test_stage_keeps_the_staging_status_the_ci_account_set_and_runs_nothing_again(run_cli, hub, tmp_path):
    log = tmp_path / "log"
    (hub.repo.path / ".cmem-push.json").write_text(json.dumps(
        {"stage": {"ci_account": CI}, "deploy": {"staging": f"echo deploy >> {log}"}}))
    hub.status(hub.tip("staging"), "cmem-push/staging", "success", CI)
    code, found, _ = run(run_cli, hub, "stage")
    assert code == 0 and found["staging"] is None and not log.exists() and found["warnings"] == []
