"""stage through the real CLI against a stand-in GitHub that really merges into a throwaway origin."""
import json

from cmem_push import ledger, records
from fakes.stage_fakes import RED, hub  # noqa: F401

SLUG = "acme/widget"


def stage(run_cli, hub, *more):
    code, out, err = run_cli("stage", "--repo", hub.repo.path, "--json", *more)
    return code, json.loads(out), err


def parents(hub, commit):
    return hub.repo.git("rev-list", "--parents", "-n", "1", commit, cwd=hub.repo.origin).split()[1:]


def test_ready_pull_requests_land_one_at_a_time_pinned_to_the_head_that_was_checked(run_cli, hub):
    before = hub.tip("staging")
    one, two = hub.open(1), hub.open(2)
    hub.open(3, checks=RED)
    code, found, err = stage(run_cli, hub)
    assert code == 0, err
    assert [(pr["number"], pr["sha"]) for pr in found["landed"]] == [(1, one), (2, two)] and found["ready"] == []
    assert [entry["number"] for entry in found["skipped"]] == [3]
    first, second = (pr["commit"] for pr in found["landed"])
    assert parents(hub, first) == [before, one] and parents(hub, second) == [first, two]
    assert hub.tip("staging") == second and hub.pr(3)["state"] == "OPEN"
    merges = [call["argv"] for call in hub.calls(r"^pr merge")]
    assert merges == [["pr", "merge", "1", "--repo", SLUG, "--merge", "--match-head-commit", one],
                      ["pr", "merge", "2", "--repo", SLUG, "--merge", "--match-head-commit", two]]
    assert "admin_used" not in hub.state(), "stage never merges with an admin bypass"
    assert "landed      #1 Change 1 (octo, " in err and "skipped     #3" in err


def test_a_landing_is_recorded_and_the_comment_says_staging_not_released(run_cli, hub):
    sha = hub.open(1)
    code, found, _ = stage(run_cli, hub)
    commit = found["landed"][0]["commit"]
    rows = records.pr_actions(SLUG)
    assert code == 0 and [(row["pr"], row["sha"], row["action"]) for row in rows] == [(1, sha, "landed")]
    assert rows[0]["note"] == f"landed on staging as {commit}"
    said = hub.state()["comments"]["1"]
    assert len(said) == 1 and "on staging (`staging`)" in said[0] and "next promotion to `main`" in said[0]
    assert commit[:8] in said[0] and "release" not in said[0].lower()
    last = ledger.last("stage")
    assert last["outcome"] == "ok" and last["detail"]["landed"] == [1]
    assert [step["name"] for step in last["detail"]["steps"]] == ["read", "land #1"]


def test_an_account_that_may_only_read_is_stopped_before_anything_is_touched(run_cli, hub):
    hub.open(1)
    hub.set(user="guest", permissions={"boss": "admin", "guest": "read"})
    code, found, err = stage(run_cli, hub)
    assert code == 3 and found["ok"] is False
    assert "stage needs write permission on acme/widget: guest has read. Nothing was changed." in err
    assert hub.calls(r"^pr (merge|list|comment)") == [] and hub.pr(1)["state"] == "OPEN"
    code, found, _ = stage(run_cli, hub, "--dry-run")
    assert code == 0 and [pr["number"] for pr in found["ready"]] == [1], "a dry run is open to readers"


def test_the_configured_merge_method_and_squash_title_are_used(run_cli, hub):
    (hub.repo.path / ".cmem-push.json").write_text(json.dumps(
        {"merge": {"method": "squash", "subject": "{title} by {author} (#{number})"}}))
    before, sha = hub.tip("staging"), hub.open(7)
    code, found, err = stage(run_cli, hub)
    assert code == 0, err
    commit = found["landed"][0]["commit"]
    assert parents(hub, commit) == [before], "a squash is one commit on the base"
    assert hub.repo.git("log", "-1", "--format=%s", commit, cwd=hub.repo.origin) == "Change 7 by octo (#7)"
    assert hub.calls(r"^pr merge")[0]["argv"][5:] == ["--squash", "--match-head-commit", sha, "--subject",
                                                      "Change 7 by octo (#7)"]


def test_a_merge_github_refuses_is_a_skip_with_its_reason_and_the_rest_still_lands(run_cli, hub):
    hub.open(1)
    hub.open(2)
    hub.set(fail=[{"match": r"^pr merge 1 ", "stderr": "GraphQL: At least 1 approving review is required"}])
    code, found, err = stage(run_cli, hub)
    assert code == 0, err
    assert [pr["number"] for pr in found["landed"]] == [2]
    assert found["skipped"][0]["reasons"] == ["GitHub refused the merge: GraphQL: At least 1 approving review is required"]
    assert [row["pr"] for row in records.pr_actions(SLUG)] == [2], "a refused merge leaves no landed record"


def test_a_head_that_moved_after_it_was_checked_is_not_merged(run_cli, hub):
    sha = hub.open(1)
    hub.set(fail=[{"match": r"^pr merge 1 .*--match-head-commit " + sha,
                   "stderr": "Head branch was modified. Review and try the merge again."}])
    code, found, _ = stage(run_cli, hub)
    assert code == 0 and found["landed"] == [] and hub.pr(1)["state"] == "OPEN"
    assert found["skipped"][0]["reasons"] == ["GitHub refused the merge: Head branch was modified. Review and "
                                              "try the merge again."]


def test_a_comment_that_cannot_be_posted_is_a_warning_because_the_change_has_landed(run_cli, hub):
    hub.open(1)
    hub.set(fail=[{"match": r"^pr comment", "stderr": "gh: comments are locked"}])
    code, found, err = stage(run_cli, hub)
    assert code == 0 and [pr["number"] for pr in found["landed"]] == [1]
    assert found["warnings"] == ["#1 landed, but the comment could not be posted: gh pr comment failed (1): "
                                 "gh: comments are locked"]
    assert "warning: #1 landed, but the comment" in err


def test_what_is_stacked_on_a_landed_pull_request_waits_in_this_build(run_cli, hub):
    hub.open(1)
    hub.open(2, base="feat/1")
    code, found, _ = stage(run_cli, hub)
    assert code == 0 and [pr["number"] for pr in found["landed"]] == [1]
    assert found["skipped"][0]["reasons"] == ["is stacked on #1, which landed in this run: this build cannot "
                                              "retarget it to staging yet"]
