"""What stage does when it merged a pull request and then could not read back what landed. The merge
cannot be taken back, so it is written down, nothing lands on top of it, and the next run looks again."""
import json

from cmem_push import ledger, records
from fakes.stage_fakes import hub  # noqa: F401

SLUG = "acme/widget"


def stage(run_cli, hub, *more):
    code, out, err = run_cli("stage", "--repo", hub.repo.path, "--json", *more)
    return code, json.loads(out), err


def test_a_landing_that_could_not_be_read_back_is_blocked_and_the_next_run_settles_it(run_cli, hub):
    (hub.repo.path / ".cmem-push.json").write_text(json.dumps({"review": {"trusted_reviewers": ["ci"]}}))
    hub.open(1)
    hub.open(2)
    hub.set(fail=[{"match": r"^pr view 1 .*mergeCommit", "stderr": "gh: bad gateway (HTTP 502)", "times": 1}])
    code, found, err = stage(run_cli, hub)
    tip = hub.tip("staging")
    assert code == 3 and hub.pr(1)["state"] == "MERGED" and hub.pr(2)["state"] == "OPEN"
    assert found["incident"]["number"] == 1 and "what landed could not be checked" in found["incident"]["reason"]
    assert found["could_not_check"] == [1] and "comments" not in hub.state(), "our outage is not the author's news"
    assert [row["pr"] for row in records.open_incidents(SLUG)] == [1]
    assert hub.state()["statuses"][tip][0]["state"] == "failure", "nothing may be promoted from here yet"
    assert ledger.last("stage")["outcome"] == "blocked"

    code, found, err = stage(run_cli, hub)
    assert code == 0, err
    assert found["closed_incidents"] == [{"number": 1, "why": "the credit is right now"}]
    assert [pr["number"] for pr in found["landed"]] == [2] and found["staging"]["state"] == "success"


def test_a_merge_that_github_did_although_gh_reported_an_error_counts_as_landed(run_cli, hub):
    sha = hub.open(1)
    hub.set(merge_then_fail="gh: the connection was reset")
    code, found, err = stage(run_cli, hub)
    assert code == 0, err
    assert [(pr["number"], pr["sha"]) for pr in found["landed"]] == [(1, sha)] and found["skipped"] == []
    assert records.last_pr_action(SLUG, 1)["action"] == "landed"


def test_a_merge_error_followed_by_a_failed_read_back_is_held_not_lost(run_cli, hub):
    (hub.repo.path / ".cmem-push.json").write_text(json.dumps({"review": {"trusted_reviewers": ["ci"]}}))
    hub.open(1)
    hub.open(2)
    hub.set(merge_then_fail="gh: the connection was reset",
            fail=[{"match": r"^pr view 1 .*mergeCommit", "stderr": "gh: bad gateway (HTTP 502)", "times": 1}])
    code, found, err = stage(run_cli, hub)
    assert code == 3 and hub.pr(1)["state"] == "MERGED" and hub.pr(2)["state"] == "OPEN"
    assert found["incident"]["number"] == 1 and "what landed could not be checked" in found["incident"]["reason"]
    assert found["could_not_check"] == [1] and [row["pr"] for row in records.open_incidents(SLUG)] == [1]

    hub.set(merge_then_fail="")
    code, found, err = stage(run_cli, hub)
    assert code == 0, err
    assert found["closed_incidents"] == [{"number": 1, "why": "the credit is right now"}]
    assert [pr["number"] for pr in found["landed"]] == [2]


def test_a_last_line_that_looks_like_a_secret_is_not_put_on_the_status(run_cli, hub):
    (hub.repo.path / ".cmem-push.json").write_text(json.dumps(
        {"deploy": {"staging": "printf 'token sk-%030d rejected' 7; exit 1"}}))
    hub.open(1)
    code, found, err = stage(run_cli, hub)
    said = hub.state()["statuses"][hub.tip("staging")][0]["description"]
    assert code == 1 and said == "deploy.staging failed: its last line looks like it holds a secret, so it is not shown"
    assert "sk-0000" not in err + json.dumps(found) + json.dumps(ledger.last("stage"))
