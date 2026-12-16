"""promote through the real CLI: what has to be true before staging goes to production, and that a
refusal changes nothing."""
import json

from cmem_push import records
from fakes.stage_fakes import RED, hub, preflight  # noqa: F401

SLUG = "acme/widget"
SCHEDULED = {"GITHUB_EVENT_NAME": "schedule"}


def promote(run_cli, hub, *more, env=SCHEDULED):
    code, out, err = run_cli("promote", "--repo", hub.repo.path, "--json", *more, env=env)
    return code, json.loads(out), err


def staged(hub, status=("success", "boss")):
    """One commit on staging that production does not have, with the staging status on it."""
    hub.repo.git("checkout", "-q", "-B", "work", "origin/staging")
    sha = hub.repo.commit("feature.txt", "new\n", "a staged change")
    hub.repo.git("push", "-q", "origin", "work:staging")
    hub.repo.git("checkout", "-q", "main")
    if status:
        hub.status(sha, "cmem-push/staging", *status)
    return sha


def test_a_scheduled_run_moves_production_to_the_exact_commit_preflight_checked(run_cli, hub, preflight):
    before, sha = hub.tip("main"), staged(hub)
    code, found, err = promote(run_cli, hub)
    assert code == 0, err
    assert hub.tip("main") == sha and hub.tip("staging") == sha
    assert found["promoted"] == {"from": before, "to": sha, "commits": 1}
    assert preflight.asked() == [{"from": sha, "to": before, "repo": str(hub.repo.path)}], "pinned commits, not names"
    assert [(s["context"], s["state"], s["creator"]) for s in hub.state()["statuses"][sha]][0] == (
        "cmem-push/preflight", "success", "ci")
    assert f"promoted main from {before[:8]} to {sha[:8]} (1 commit)" in err


def test_a_dry_run_checks_everything_and_changes_nothing(run_cli, hub, preflight):
    before, sha = hub.tip("main"), staged(hub)
    code, found, err = promote(run_cli, hub, "--dry-run", env={})
    assert code == 0, err
    assert found["promoted"] is None and found["would_promote"] == {"from": before, "to": sha, "commits": 1}
    assert hub.tip("main") == before and len(preflight.asked()) == 1
    assert hub.calls(r"--method POST") == [] and f"would promote main from {before[:8]} to {sha[:8]}" in err


def test_nothing_to_promote_is_not_a_failure(run_cli, hub, preflight):
    code, found, err = promote(run_cli, hub)
    assert code == 0 and found["promoted"] is None and found["refused"] == []
    assert "nothing to promote: staging and main are the same commit" in err and preflight.asked() == []


def test_a_repo_with_one_branch_has_nothing_to_promote(run_cli, hub, preflight):
    (hub.repo.path / ".cmem-push.json").write_text(json.dumps({"base": "main"}))
    code, found, err = promote(run_cli, hub)
    assert code == 0 and "one branch" in err and hub.calls() == []


def test_every_reason_it_will_not_promote_is_listed_and_nothing_changes(run_cli, hub, preflight):
    before, sha = hub.tip("main"), staged(hub, status=("failure", "boss", "deploy.smoke.staging failed: 503"))
    hub.checks(sha, RED)
    records.add_pr_action(SLUG, 7, "a" * 40, "incident", note="landed on staging as abc, but something")
    code, found, err = promote(run_cli, hub)
    assert code == 1 and hub.tip("main") == before
    assert found["refused"] == [
        "open incident on #7: landed on staging as abc, but something",
        f"cmem-push/staging is failure on {sha[:8]} (deploy.smoke.staging failed: 503)",
        "checks failing: tests"]
    assert preflight.asked() == [], "preflight is not run for a commit that cannot go anyway"
    assert hub.calls(r"--method POST") == []


def test_the_staging_status_has_to_be_there_and_from_a_trusted_account(run_cli, hub, preflight):
    sha = staged(hub, status=None)
    assert promote(run_cli, hub)[1]["refused"] == [f"no cmem-push/staging status on {sha[:8]}"]
    hub.status(sha, "cmem-push/staging", "success", "mallory")
    hub.checks(sha, [{"name": "tests", "status": "in_progress", "conclusion": None}])
    code, found, _ = promote(run_cli, hub)
    assert code == 1 and found["refused"] == [
        "the cmem-push/staging status is from mallory, who is neither an admin nor a trusted reviewer",
        "checks still running: tests"]


def test_a_failed_preflight_stops_the_promotion_and_says_so_on_the_commit(run_cli, hub, preflight):
    before, sha = hub.tip("main"), staged(hub)
    preflight.answer(ok=False, blocking=["migration 0003 drops a column production still reads"])
    code, found, err = promote(run_cli, hub)
    assert code == 1 and hub.tip("main") == before
    assert found["refused"] == ["preflight: migration 0003 drops a column production still reads"]
    assert [(s["context"], s["state"], s["description"]) for s in hub.state()["statuses"][sha]][0] == (
        "cmem-push/preflight", "failure", "migration 0003 drops a column production still reads")


def test_preflight_that_cannot_be_loaded_is_blocked_never_a_pass(run_cli, hub, preflight):
    before = hub.tip("main")
    staged(hub)
    preflight.answer(missing=True)
    code, found, err = promote(run_cli, hub)
    assert code == 3 and found["ok"] is False and hub.tip("main") == before
    assert "promote needs preflight, and it could not be loaded" in err and hub.calls(r"--method POST") == []


def test_production_with_commits_staging_does_not_have_is_not_overwritten(run_cli, hub, preflight):
    staged(hub)
    hotfix = hub.repo.commit("hotfix.txt", "fix\n", "sent straight to production")
    hub.repo.git("push", "-q", "origin", "main")
    code, found, err = promote(run_cli, hub)
    assert code == 1 and hub.tip("main") == hotfix and preflight.asked() == []
    assert found["refused"] == ["main has 1 commit staging does not: bring it into staging first"]


def test_a_branch_that_moved_while_it_was_checked_stops_the_run(run_cli, hub, preflight):
    before, sha = hub.tip("main"), staged(hub)
    preflight.answer(meanwhile="git checkout -q -B late origin/staging && git commit -q --allow-empty -m late "
                               "&& git push -q origin late:staging && git checkout -q main")
    code, found, err = promote(run_cli, hub)
    late = hub.tip("staging")
    assert code == 1 and hub.tip("main") == before and late != sha
    assert found["refused"] == [f"staging moved from {sha[:8]} to {late[:8]} while it was being checked: nothing "
                                "was promoted, and the next run checks the new commit"]
