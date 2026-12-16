"""Staging has to stay green: while the checks on its tip fail, nothing more lands. And an incident
is known on a machine whose ledger never saw it, from the status the first run left on staging."""
import json

from cmem_push import records
from fakes.stage_fakes import RED, hub  # noqa: F401

SLUG = "acme/widget"


def stage(run_cli, hub, *more, **kw):
    code, out, err = run_cli("stage", "--repo", hub.repo.path, "--json", *more, **kw)
    return code, json.loads(out), err


def test_while_staging_is_red_nothing_lands_and_the_merge_that_turned_it_red_is_named(run_cli, hub):
    hub.open(1)
    hub.open(2)
    code, found, _ = stage(run_cli, hub)
    first, second = (pr["commit"] for pr in found["landed"])
    hub.checks(second, RED)
    hub.open(3)
    merged = len(hub.calls(r"^pr merge"))
    code, found, err = stage(run_cli, hub)
    assert code == 1 and found["landed"] == [] and len(hub.calls(r"^pr merge")) == merged
    assert found["red"] == {"tip": second, "checks": ["tests"], "commit": second, "pr": 2,
                            "subject": "Merge pull request #2 from feat/2"}
    assert [pr["number"] for pr in found["ready"]] == [3], "the queue is still shown"
    assert f"staging is red: tests failing on {second[:8]}. It turned red with #2 ({second[:8]} Merge pull request" in err
    assert "Nothing lands until it is green" in err and found["staging"] is None

    hub.checks(second, [{"name": "tests", "status": "completed", "conclusion": "success"}])  # CI was fixed or rerun
    code, found, _ = stage(run_cli, hub)
    assert code == 0 and found["red"] is None and [pr["number"] for pr in found["landed"]] == [3]


def test_a_red_streak_is_traced_back_to_where_it_began(run_cli, hub):
    hub.open(1)
    hub.open(2)
    _, found, _ = stage(run_cli, hub)
    first, second = (pr["commit"] for pr in found["landed"])
    hub.checks(first, RED)
    hub.checks(second, RED)
    code, found, _ = stage(run_cli, hub)
    assert code == 1 and (found["red"]["tip"], found["red"]["commit"], found["red"]["pr"]) == (second, first, 1)


def test_a_dry_run_says_staging_is_red_and_changes_nothing(run_cli, hub):
    hub.checks(hub.tip("staging"), RED)
    hub.open(1)
    code, found, err = stage(run_cli, hub, "--dry-run")
    assert code == 0 and found["red"]["checks"] == ["tests"] and found["red"]["pr"] is None
    assert "staging is red" in err and [pr["number"] for pr in found["ready"]] == [1]


def test_checks_still_running_on_the_tip_do_not_hold_the_queue(run_cli, hub):
    hub.checks(hub.tip("staging"), [{"name": "tests", "status": "in_progress", "conclusion": None}])
    hub.open(1)
    code, found, _ = stage(run_cli, hub)
    assert code == 0 and found["red"] is None and [pr["number"] for pr in found["landed"]] == [1]


def test_an_incident_is_known_on_a_machine_with_an_empty_ledger_from_the_status_on_staging(run_cli, hub, tmp_path):
    (hub.repo.path / ".cmem-push.json").write_text(json.dumps(
        {"merge": {"method": "squash"}, "review": {"trusted_reviewers": ["ci"]}}))
    hub.open(1)
    hub.open(2)
    hub.set(squash_author="mallory")
    assert stage(run_cli, hub)[0] == 1
    elsewhere = {"CMEM_PUSH_HOME": str(tmp_path / "another-machine")}
    code, found, err = stage(run_cli, hub, env=elsewhere)
    assert code == 1 and found["landed"] == [] and [entry["number"] for entry in found["incidents"]] == [1]
    assert "credited to mallory" in found["incidents"][0]["reason"]

    hub.set(squash_author=None, people={"octo": "Octo <mallory@example.invalid>"})
    code, found, err = stage(run_cli, hub, env=elsewhere)
    assert code == 0, err
    assert found["closed_incidents"] == [{"number": 1, "why": "the credit is right now"}]
    assert [pr["number"] for pr in found["landed"]] == [2] and found["staging"]["state"] == "success"


def test_an_incident_status_from_an_account_that_is_not_trusted_is_not_taken_up(run_cli, hub, tmp_path):
    hub.status(hub.tip("staging"), "cmem-push/staging", "failure", "mallory", "incident on #9: made up")
    hub.open(1)
    code, found, _ = stage(run_cli, hub)
    assert code == 0 and found["incidents"] == [] and [pr["number"] for pr in found["landed"]] == [1]
    assert records.open_incidents(SLUG) == []
