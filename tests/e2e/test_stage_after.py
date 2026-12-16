"""After the last merge: the staging deploy, its smoke check and the repo's own end-of-run check run
on the new staging tip, and cmem-push/staging says how that went."""
import json

from fakes.stage_fakes import hub  # noqa: F401

SLUG = "acme/widget"


def stage(run_cli, hub, *more):
    code, out, err = run_cli("stage", "--repo", hub.repo.path, "--json", *more)
    return code, json.loads(out), err


def configure(hub, deploy="", smoke="", after="", **more):
    (hub.repo.path / ".cmem-push.json").write_text(json.dumps(
        {"deploy": {"staging": deploy, "smoke": {"staging": smoke}}, "gate": {"after_stage": after}, **more}))


def staging_status(hub, sha):
    return [(s["state"], s["creator"], s["description"]) for s in hub.state()["statuses"].get(sha, [])
            if s["context"] == "cmem-push/staging"]


def test_deploy_smoke_and_the_end_of_run_check_run_on_the_new_tip_then_the_status_is_set(run_cli, hub, tmp_path):
    log = tmp_path / "log"
    say = "echo {} $(git rev-parse HEAD) $(ls file1.txt) >> " + str(log)
    configure(hub, say.format("deploy"), say.format("smoke"), say.format("after"))
    hub.open(1)
    code, found, err = stage(run_cli, hub)
    tip = hub.tip("staging")
    assert code == 0, err
    assert log.read_text().splitlines() == [f"{name} {tip} file1.txt" for name in ("deploy", "smoke", "after")]
    assert found["staging"] == {"sha": tip, "state": "success", "description": "1 landed; deploy.staging, "
                                "deploy.smoke.staging and gate.after_stage passed",
                                "ran": ["deploy.staging", "deploy.smoke.staging", "gate.after_stage"]}
    assert staging_status(hub, tip) == [("success", "ci", found["staging"]["description"])]
    assert f"cmem-push/staging is success on {tip[:8]}" in err
    assert hub.repo.git("status", "--porcelain") == "?? .cmem-push.json", "the commands ran in a work tree of their own"


def test_a_failed_smoke_check_fails_the_status_and_the_run(run_cli, hub, tmp_path):
    log = tmp_path / "log"
    configure(hub, f"echo deploy >> {log}", "echo 'GET /health'; echo '503 from staging'; exit 1", f"echo after >> {log}")
    hub.open(1)
    code, found, err = stage(run_cli, hub)
    tip = hub.tip("staging")
    assert code == 1 and [pr["number"] for pr in found["landed"]] == [1]
    assert log.read_text() == "deploy\n", "what comes after a failure is not run"
    assert found["staging"]["state"] == "failure" and found["staging"]["ran"] == ["deploy.staging", "deploy.smoke.staging"]
    assert staging_status(hub, tip) == [("failure", "ci", "deploy.smoke.staging failed: 503 from staging")]


def test_with_nothing_set_the_status_still_says_what_landed(run_cli, hub):
    hub.open(1)
    code, found, _ = stage(run_cli, hub)
    assert code == 0 and staging_status(hub, hub.tip("staging")) == [
        ("success", "ci", "1 landed; no staging deploy, smoke or end-of-run check is set")]


def test_nothing_landed_and_a_trusted_success_already_there_means_nothing_to_do(run_cli, hub, tmp_path):
    log = tmp_path / "log"
    configure(hub, f"echo deploy >> {log}")
    tip = hub.tip("staging")
    hub.status(tip, "cmem-push/staging", "success", "boss", "earlier")
    code, found, _ = stage(run_cli, hub)
    assert code == 0 and found["staging"] is None and not log.exists()
    assert staging_status(hub, tip) == [("success", "boss", "earlier")]


def test_a_tip_with_no_status_or_a_failed_one_is_tried_again_even_when_nothing_landed(run_cli, hub, tmp_path):
    log = tmp_path / "log"
    configure(hub, f"echo deploy >> {log}", review={"trusted_reviewers": ["ci"]})
    tip = hub.tip("staging")
    code, found, _ = stage(run_cli, hub)
    assert code == 0 and found["staging"]["state"] == "success" and log.read_text() == "deploy\n"
    assert staging_status(hub, tip) == [("success", "ci", "nothing landed; deploy.staging passed")]
    hub.status(tip, "cmem-push/staging", "failure", "ci", "deploy.staging failed: flaky")
    code, found, _ = stage(run_cli, hub)
    assert code == 0 and log.read_text() == "deploy\ndeploy\n" and staging_status(hub, tip)[0][0] == "success"
    code, found, _ = stage(run_cli, hub)
    assert found["staging"] is None and log.read_text() == "deploy\ndeploy\n", "the run's own account is trusted here"


def test_a_status_from_an_account_that_is_not_trusted_is_done_again_and_says_why(run_cli, hub, tmp_path):
    log = tmp_path / "log"
    configure(hub, f"echo deploy >> {log}")
    hub.status(hub.tip("staging"), "cmem-push/staging", "success", "ci", "earlier")
    code, found, err = stage(run_cli, hub)
    assert code == 0 and log.read_text() == "deploy\n"
    assert found["warnings"] == ["the cmem-push/staging status on staging is from ci, who is neither an admin nor a "
                                 "trusted reviewer, so the staging commands ran again. If that account is your CI, "
                                 "list it in review.trusted_reviewers."]


def test_a_command_that_could_not_run_is_an_error_status_and_exit_3(run_cli, hub):
    configure(hub, "echo 'sh: flyctl: command not found' >&2; exit 127")
    hub.open(1)
    code, found, _ = stage(run_cli, hub)
    assert code == 3 and [pr["number"] for pr in found["landed"]] == [1]
    assert staging_status(hub, hub.tip("staging")) == [
        ("error", "ci", "deploy.staging could not run: the deploy.staging command was not found (sh: flyctl: command not found)")]


def test_an_incident_fails_the_status_and_nothing_is_deployed(run_cli, hub, tmp_path):
    log = tmp_path / "log"
    configure(hub, f"echo deploy >> {log}", merge={"method": "squash"})
    hub.open(1)
    hub.set(squash_author="mallory")
    code, found, _ = stage(run_cli, hub)
    tip = hub.tip("staging")
    assert code == 1 and not log.exists()
    assert staging_status(hub, tip) == [("failure", "ci", f"incident on #1: the squash commit {tip[:8]} is credited "
                                         "to mallory, not to octo")]


def test_a_dry_run_runs_no_command_and_sets_no_status(run_cli, hub, tmp_path):
    log = tmp_path / "log"
    configure(hub, f"echo deploy >> {log}")
    hub.open(1)
    code, found, err = stage(run_cli, hub, "--dry-run")
    assert code == 0 and not log.exists() and found["staging"] is None
    assert hub.calls(r"statuses/[0-9a-f]+ --method POST") == [] and "then would run: deploy.staging" in err
