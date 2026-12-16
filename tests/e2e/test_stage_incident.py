"""A landing that cost the contributor the credit is an incident: the run stops, and later runs hold
until the cause is gone. Nobody has to clear it by hand when it is."""
import json

from cmem_push import records
from fakes.stage_fakes import hub  # noqa: F401

SLUG = "acme/widget"


def stage(run_cli, hub, *more):
    code, out, err = run_cli("stage", "--repo", hub.repo.path, "--json", *more)
    return code, json.loads(out), err


def squash(hub):
    (hub.repo.path / ".cmem-push.json").write_text(json.dumps({"merge": {"method": "squash"}}))


def test_a_squash_credited_to_someone_else_stops_the_run_and_is_recorded(run_cli, hub):
    squash(hub)
    sha = hub.open(1)
    hub.open(2)
    hub.set(squash_author="mallory")
    code, found, err = stage(run_cli, hub)
    commit = hub.tip("staging")
    reason = f"the squash commit {commit[:8]} is credited to mallory, not to octo"
    assert code == 1, err
    assert found["incident"] == {"number": 1, "commit": commit, "reason": reason}
    assert [pr["number"] for pr in found["landed"]] == [1], "it is on the base: that cannot be taken back"
    assert found["skipped"][0]["reasons"] == ["not tried: the run stopped at the incident on #1"]
    assert hub.pr(2)["state"] == "OPEN" and len(hub.calls(r"^pr merge")) == 1
    rows = records.pr_actions(SLUG)
    assert [(row["pr"], row["sha"], row["action"]) for row in rows] == [(1, sha, "incident")]
    assert rows[0]["note"] == f"landed on staging as {commit}, but {reason}"
    assert [row["pr"] for row in records.open_incidents(SLUG)] == [1]
    said = hub.state()["comments"]["1"][0]
    assert reason in said and "incident" in said and "release" not in said.lower()
    assert f"INCIDENT    #1: {reason}" in err


def test_github_merging_another_way_than_it_was_asked_is_an_incident(run_cli, hub):
    sha = hub.open(1)
    hub.set(merge_as="squash")
    code, found, _ = stage(run_cli, hub)
    assert code == 1 and found["incident"]["reason"] == (
        f"{hub.tip('staging')[:8]} is not a merge commit, so the commits of the checked head {sha[:8]} "
        "did not land unchanged")


def test_the_next_run_lands_nothing_while_the_cause_is_still_there(run_cli, hub):
    squash(hub)
    hub.open(1)
    hub.open(2)
    hub.set(squash_author="mallory")
    stage(run_cli, hub)
    tip = hub.tip("staging")
    code, found, err = stage(run_cli, hub)
    assert code == 1 and found["landed"] == [] and hub.tip("staging") == tip
    assert [(entry["number"], entry["commit"]) for entry in found["incidents"]] == [(1, tip)]
    assert "credited to mallory" in found["incidents"][0]["reason"]
    assert [pr["number"] for pr in found["ready"]] == [2], "the queue is still shown"
    assert "nothing was landed: 1 open incident" in err
    assert len(records.pr_actions(SLUG)) == 1, "the same incident is not recorded twice"


def test_the_next_run_closes_an_incident_whose_cause_is_gone_and_goes_on(run_cli, hub):
    squash(hub)
    sha = hub.open(1)
    hub.open(2)
    hub.set(squash_author="mallory")
    stage(run_cli, hub)
    hub.set(squash_author=None, people={"octo": "Octo <mallory@example.invalid>"})  # GitHub now knows whose address it is
    code, found, err = stage(run_cli, hub)
    assert code == 0, err
    assert found["incidents"] == [] and [pr["number"] for pr in found["landed"]] == [2]
    assert found["closed_incidents"] == [{"number": 1, "why": "the credit is right now"}]
    rows = records.pr_actions(SLUG)
    assert [(row["pr"], row["action"]) for row in rows] == [(1, "incident"), (1, "landed"), (2, "landed")]
    assert rows[1]["sha"] == sha and rows[1]["note"] == "incident closed: the credit is right now"
    assert records.open_incidents(SLUG) == []


def test_a_dry_run_shows_open_incidents_and_closes_none(run_cli, hub):
    hub.open(2)
    records.add_pr_action(SLUG, 1, "a" * 40, "incident", note="landed on staging as abc, but something")
    code, found, err = stage(run_cli, hub, "--dry-run")
    assert code == 0 and found["incidents"] == [{"number": 1, "commit": None,
                                                 "reason": "landed on staging as abc, but something"}]
    assert "open incident on #1" in err and len(records.pr_actions(SLUG)) == 1
    assert hub.calls(r"^pr view") == [], "a dry run asks GitHub nothing about the incident"


def test_nothing_stacked_on_the_incident_is_moved_after_the_run_stopped(run_cli, hub):
    squash(hub)
    hub.open(1)
    hub.open(2, base="feat/1")
    hub.set(squash_author="mallory")
    code, found, _ = stage(run_cli, hub)
    assert code == 1 and hub.calls(r"^pr edit") == [] and hub.pr(2)["base"] == "feat/1"
    assert found["skipped"][0]["reasons"] == ["not tried: the run stopped at the incident on #1"]
