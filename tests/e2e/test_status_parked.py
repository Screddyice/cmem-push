"""status lists the parked pull requests and why: GitHub's label says which, the ledger says why, and
when GitHub cannot be read the ledger's own list is shown and named as that."""
import json

from cmem_push import records
from fakes.stage_fakes import hub  # noqa: F401

SLUG = "acme/widget"


def status(run_cli, hub):
    code, out, err = run_cli("status", "--repo", hub.repo.path, "--json")
    return code, json.loads(out), err


def park(number, sha, why):
    records.add_pr_action(SLUG, number, sha, "blocked", verdict="parked", note=f"parked: {why}")


def test_parked_pull_requests_are_listed_with_the_reason(run_cli, hub):
    one = hub.open(1, labels=["parked"], title="Faster search")
    hub.open(2)
    three = hub.open(3)
    park(1, one, "4 heads of this pull request were reviewed and none passed")
    park(3, three, "out of rounds")  # its label was taken off since: back in the queue
    code, found, err = status(run_cli, hub)
    assert code == 0, err
    assert [(pr["number"], pr["title"], pr["why"]) for pr in found["parked"]] == [
        (1, "Faster search", "4 heads of this pull request were reviewed and none passed")]
    assert found["parked"][0]["since"] and found["warnings"] == []
    assert "parked: 1" in err and "#1 Faster search: 4 heads of this pull request were reviewed and none passed" in err


def test_a_reason_this_ledger_does_not_know_comes_from_the_review_status(run_cli, hub):
    sha = hub.open(1, labels=["parked"], review=None)
    hub.status(sha, "cmem-push/review", "failure", "boss", "parked: the score stayed under 0.80")
    hub.open(2, labels=["parked"], review=None)
    code, found, err = status(run_cli, hub)
    assert code == 0 and [pr["why"] for pr in found["parked"]] == ["the score stayed under 0.80", ""]
    assert "#2 Change 2: this machine does not know why; the comment on the pull request says it" in err


def test_when_github_cannot_be_read_the_ledger_answers_and_says_so(run_cli, hub):
    park(7, "a" * 40, "out of rounds")
    park(8, "b" * 40, "out of heads")
    records.add_pr_action(SLUG, 8, "c" * 40, "landed")
    records.add_pr_action(SLUG, 9, "d" * 40, "blocked", note="maintainers may not edit")
    hub.set(fail=[{"match": "^pr list", "stderr": "gh: not signed in"}])
    code, found, err = status(run_cli, hub)
    assert code == 0 and [(pr["number"], pr["why"]) for pr in found["parked"]] == [(7, "out of rounds")]
    assert len(found["warnings"]) == 1 and found["warnings"][0].startswith(
        "GitHub could not be read, so the parked list is what this machine's ledger remembers: ")
    assert "gh: not signed in" in err


def test_nothing_parked_is_said(run_cli, hub):
    hub.open(1)
    code, found, err = status(run_cli, hub)
    assert code == 0 and found["parked"] == [] and "parked: none" in err
