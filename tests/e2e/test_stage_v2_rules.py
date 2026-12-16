"""The version 2 rules through the real CLI: what triage said, and the paths no pull request may change."""
import json

from cmem_push import records
from fakes.stage_fakes import hub  # noqa: F401

SLUG = "acme/widget"
VERDICTS = {"SHIP": {"means": "ready", "next": "land"}, "REWORK": {"means": "needs work", "next": "finish"},
            "HOLD": {"means": "wait", "next": "hold"}}


def stage(run_cli, hub, *more):
    code, out, err = run_cli("stage", "--repo", hub.repo.path, "--json", *more)
    return code, json.loads(out), err


def test_a_repo_with_its_own_verdicts_lands_only_what_triage_said_to_land(run_cli, hub):
    (hub.repo.path / ".cmem-push.json").write_text(json.dumps(
        {"triage": {"verdicts": VERDICTS, "protected_verdict": "HOLD"}}))
    one, two = hub.open(1), hub.open(2)
    hub.open(3)
    records.add_pr_action(SLUG, 1, one, "triaged", verdict="SHIP", confidence=0.93)
    records.add_pr_action(SLUG, 2, two, "triaged", verdict="REWORK", confidence=0.88)
    code, found, err = stage(run_cli, hub)
    assert code == 0, err
    assert [pr["number"] for pr in found["landed"]] == [1]
    assert {entry["number"]: entry["reasons"] for entry in found["skipped"]} == {
        2: ["its last triage verdict is REWORK (next: finish), not one that lands"],
        3: ["has no triage verdict, and this repo lands only what triage says to land: run cmem-push triage"]}


def test_a_change_to_a_forbidden_path_is_skipped_in_a_dry_run_and_a_real_one(run_cli, hub):
    (hub.repo.path / ".cmem-push.json").write_text(json.dumps(
        {"paths": {"forbidden": [{"glob": "LICENSE", "why": "not changed by a pull request"}]}}))
    hub.open(1, files={"LICENSE": "mine\n"})
    hub.open(2)
    why = ["forbidden path (paths.forbidden): LICENSE matches LICENSE: not changed by a pull request"]
    code, found, _ = stage(run_cli, hub, "--dry-run")
    assert code == 0 and [pr["number"] for pr in found["ready"]] == [2] and found["skipped"][0]["reasons"] == why
    code, found, _ = stage(run_cli, hub)
    assert code == 0 and [pr["number"] for pr in found["landed"]] == [2] and found["skipped"][0]["reasons"] == why
    assert hub.pr(1)["state"] == "OPEN"


def test_a_stack_is_held_by_a_rule_its_bottom_breaks(run_cli, hub):
    (hub.repo.path / ".cmem-push.json").write_text(json.dumps(
        {"paths": {"forbidden": [{"glob": "LICENSE", "why": "no"}]}}))
    hub.open(1, files={"LICENSE": "mine\n"})
    hub.open(2, base="feat/1")
    code, found, _ = stage(run_cli, hub)
    assert code == 0 and found["landed"] == []
    assert found["skipped"][1]["reasons"] == ["is stacked on #1, which would not land (forbidden path "
                                              "(paths.forbidden): LICENSE matches LICENSE: no)"]
