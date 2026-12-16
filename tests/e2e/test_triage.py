"""triage through the real CLI: take stock of the open PRs, judge the new ones, record, change nothing."""
import json

import pytest

from cmem_push import records
from fakes.model_fakes import fake_jev, fake_jury  # noqa: F401
from fakes.pr_fakes import pr_world  # noqa: F401

LINES = "".join(f"line {n}\n" for n in range(1, 31))
SLUG = "acme/widget"
WRITES = r"^pr (comment|close|edit|merge)|^label |^api (?!graphql ).*(--method|-X) (POST|PATCH|PUT|DELETE)"


def opinion(summary, findings=()):
    return {"verdict": "changes_requested" if findings else "approve", "summary": summary, "findings": list(findings)}


def choice(label, confidence=0.93):
    return {"verdict": {"choice": label, "confidence": confidence, "probabilities": {label: confidence, "x": 0.02}}}


@pytest.fixture
def world(pr_world, fake_jury, fake_jev):
    pr_world.repo.commit("app.py", LINES, "add app")
    pr_world.repo.git("push", "-q", "origin", "main")
    pr_world.jury, pr_world.jev = fake_jury, fake_jev
    fake_jury.set(chain=["codex", "devin"], peers={"codex": opinion(
        "REWORK: right fix, no test.", ["[blocking] add a test for line one"])})
    fake_jev.set(answers=choice("REWORK"))
    return pr_world


def edit(first="LINE ONE\n"):
    return [("app.py", LINES.replace("line 1\n", first, 1))]


def triage(run_cli, world, *args):
    code, out, err = run_cli("triage", "--json", *args, cwd=world.repo.path)
    return code, (json.loads(out) if out.strip() else {}), err


def rows(data):
    return {row["pr"]: row for row in data["prs"]}


def test_a_new_pr_gets_a_verdict_a_record_and_a_table_row_and_nothing_changes(run_cli, world):
    pr = world.pr(7, edit())
    world.publish()
    code, data, err = triage(run_cli, world)
    assert code == 0, err
    row = rows(data)[7]
    assert (row["author"], row["state"], row["verdict"], row["next"], row["confidence"]) == (
        "octo", "new", "REWORK", "finish", 0.93)
    assert (row["may_edit"], row["mergeable"], row["ci"], row["reason"]) == (
        True, "MERGEABLE", "green (1)", "right fix, no test.")
    assert row["gaps"] == ["add a test for line one"] and row["judged"] is True
    assert data["mode"] == "full" and data["changed"] == []
    saved, = records.pr_actions(SLUG)
    assert (saved["pr"], saved["action"], saved["verdict"], saved["confidence"], saved["sha"]) == (
        7, "triaged", "REWORK", 0.93, pr["headRefOid"])
    assert "1. add a test for line one" in saved["note"]
    assert world.gh.calls(WRITES) == [], "without --apply nothing is changed on GitHub"
    line = next(line for line in err.splitlines() if line.startswith("#7"))
    for cell in ("octo", "REWORK", "0.93", "yes", "MERGEABLE", "green (1)", "right fix, no test."):
        assert cell in line
    assert world.repo.git("status", "--porcelain") == "" and world.repo.git("branch", "--show-current") == "main"


def test_the_same_head_is_not_judged_twice_and_a_new_head_is(run_cli, world):
    world.pr(7, edit())
    world.publish()
    assert triage(run_cli, world)[0] == 0
    code, data, _ = triage(run_cli, world)
    row = rows(data)[7]
    assert code == 0 and (row["state"], row["verdict"], row["next"], row["judged"]) == ("triaged", "REWORK", "finish", False)
    assert (row["confidence"], row["reason"], row["gaps"]) == (0.93, "right fix, no test.", ["add a test for line one"])
    assert "stands: same head" in row["stands"]
    assert len(world.jury.calls("ask_peer")) == 1 and len(records.pr_actions(SLUG)) == 1
    world.pr(7, edit("LINE ONE, again\n"))
    world.publish()
    assert rows(triage(run_cli, world)[1])[7]["judged"] is True and len(records.pr_actions(SLUG)) == 2


def test_a_squash_merged_pr_is_shown_as_already_on_the_base(run_cli, world):
    world.pr(7, edit())
    world.repo.git("merge", "--squash", "-q", "pr-7")
    world.repo.git("commit", "-q", "-m", "Shout line one")
    world.repo.git("push", "-q", "origin", "main")
    world.publish()
    world.jury.set(chain=["codex"], peers={"codex": opinion("SUPERSEDED: its change is on main already.")})
    world.jev.set(answers=choice("SUPERSEDED"))
    code, data, _ = triage(run_cli, world)
    row = rows(data)[7]
    assert code == 0 and (row["verdict"], row["next"]) == ("SUPERSEDED", "close")
    assert row["landed"]["there"] and row["landed"]["how"] == "patch-id"
    assert "already on the base: commit" in json.dumps(world.jury.calls("ask_peer")[0])
    assert world.gh.calls(WRITES) == [], "a close verdict closes nothing without --apply"


def test_held_blocked_and_done_prs_are_left_alone_with_the_reason(run_cli, world):
    heads = {n: world.pr(n, [(f"f{n}.txt", "x\n")])["headRefOid"] for n in (1, 2, 3)}
    world.publish()
    records.add_pr_action(SLUG, 1, heads[1], "held", note="waits for the release")
    records.add_pr_action(SLUG, 2, heads[2], "blocked", note="needs a test")
    records.add_pr_action(SLUG, 3, heads[3], "closed")
    code, data, _ = triage(run_cli, world)
    found = rows(data)
    assert code == 0 and [found[n]["state"] for n in (1, 2, 3)] == ["held", "blocked", "done"]
    assert "waits for the release" in found[1]["reason"] and "nothing new from the author" in found[2]["reason"]
    assert "still open" in found[3]["reason"] and not any(row["judged"] for row in data["prs"])
    assert world.jury.calls() == [] and len(records.pr_actions(SLUG)) == 3


def test_an_imported_ledger_counts_as_history(run_cli, world):
    world.pr(1, [("f.txt", "x\n")])
    world.publish()
    (world.repo.path / ".cmem-push.json").write_text(json.dumps({"triage": {"import": "ledger.tsv"}}))
    (world.repo.path / "ledger.tsv").write_text("2099-01-01T00:00:00Z\t1\trun\tsiloed\t-\tocto\t-\tonboarding work\n")
    code, data, _ = triage(run_cli, world)
    assert code == 0 and rows(data)[1]["state"] == "held" and "onboarding work" in rows(data)[1]["reason"]
    code, data, _ = triage(run_cli, world, "--repo", world.repo.path)
    (world.repo.path / "ledger.tsv").unlink()
    code, data, _ = triage(run_cli, world)
    assert code == 0 and any("not found" in note for note in data["notes"]) and rows(data)[1]["judged"]


def test_a_protected_path_gets_the_protected_verdict_and_asks_no_model(run_cli, world):
    world.pr(7, [("onboarding/step.md", "hi\n")])
    world.publish()
    (world.repo.path / ".cmem-push.json").write_text(json.dumps(
        {"paths": {"protected": [{"glob": "onboarding/**", "why": "kept in-house", "owners": ["maint"]}]}}))
    code, data, _ = triage(run_cli, world)
    row = rows(data)[7]
    assert code == 0 and (row["verdict"], row["next"], row["confidence"]) == ("HOLD", "hold", 1.0)
    assert "onboarding/step.md" in row["reason"] and world.jury.calls() == []
    records.add_pr_action(SLUG, 7, row["head"], "approved")
    assert rows(triage(run_cli, world)[1])[7]["verdict"] == "REWORK", "an approved PR may touch protected paths"


def test_an_unsettled_verdict_is_recorded_blocked_with_both_opinions(run_cli, world):
    world.pr(7, edit())
    world.publish()
    world.jury.set(chain=["codex"], peers={"codex": opinion("MERGE: fine.")})
    world.jev.set(answers=choice("DECLINE"))
    code, data, _ = triage(run_cli, world)
    row = rows(data)[7]
    assert code == 0 and row["verdict"] is None and "codex said MERGE and JEV said DECLINE" in row["reason"]
    saved, = records.pr_actions(SLUG)
    assert saved["action"] == "blocked" and saved["verdict"] is None and "codex said MERGE" in saved["note"]


def test_when_no_reviewer_answers_the_run_is_blocked_and_records_nothing(run_cli, world):
    for n in (1, 2):
        world.pr(n, [(f"f{n}.txt", "x\n")])
    world.publish()
    world.jury.set(chain=["codex"], peers={"codex": {"fail": "connection reset"}})
    code, data, err = triage(run_cli, world)
    assert code == 3 and records.pr_actions(SLUG) == []
    assert all("not judged" in row["reason"] and "no reviewer answered" in row["reason"] for row in data["prs"])
    assert len(world.jury.calls("ask_peer")) == 1, "the second PR does not wait on reviewers that just failed"


def test_without_node_no_model_is_asked_and_nothing_is_recorded(run_cli, world, monkeypatch):
    world.pr(7, edit())
    world.pr(8, edit("LINE 1!\n"))
    world.publish()
    monkeypatch.setenv("CMEM_PUSH_NODE", "/nowhere/node")
    code, data, err = triage(run_cli, world)
    assert code == 3 and records.pr_actions(SLUG) == [] and "Node was not found" in err
    assert all("not judged" in row["reason"] and row["verdict"] is None for row in data["prs"])
    assert world.jury.calls("ask_peer") == [] and world.jev.calls() == []


def test_pr_author_and_limit_choose_what_is_looked_at(run_cli, world):
    world.pr(1, [("a.txt", "x\n")], author="ann")
    world.pr(2, [("b.txt", "x\n")], author="bob")
    world.pr(3, [("c.txt", "x\n")], author="bob")
    world.publish()
    assert [row["pr"] for row in triage(run_cli, world, "--author", "bob", "--limit", "1")[1]["prs"]] == [2, 3]
    found = rows(triage(run_cli, world, "--author", "bob")[1])
    assert found[2]["state"] == "triaged" and found[3]["judged"], "--limit bounds the PRs a model judges in one run"
    assert [row["pr"] for row in triage(run_cli, world, "--pr", "1", "3")[1]["prs"]] == [1, 3]
    code, data, err = triage(run_cli, world, "--pr", "99")
    assert code == 2 and "#99" in err


def test_advisory_mode_reports_and_comment_posts_the_report_once(run_cli, world):
    world.pr(7, edit())
    world.publish(permission="read")
    world.gh.rule(r"^pr comment 7 --repo acme/widget --body-file -$", "", first=True)
    code, data, err = triage(run_cli, world, "--comment")
    assert code == 0 and data["mode"] == "advisory" and "Advisory mode" in err
    posted, = world.gh.calls(WRITES)
    assert posted["joined"].startswith("pr comment 7") and data["changed"] == ["commented on #7"]
    for text in ("REWORK", "0.93", "right fix, no test.", "1. add a test for line one", "green (1)", "advisory"):
        assert text in posted["stdin"], text
    assert records.pr_actions(SLUG)[0]["verdict"] == "REWORK", "advisory mode still records the run"
    triage(run_cli, world, "--comment")
    assert len(world.gh.calls(WRITES)) == 1, "a verdict that stands is not posted again"


def test_a_pr_that_cannot_be_read_is_reported_and_the_rest_goes_on(run_cli, world):
    world.pr(1, [("a.txt", "x\n")])
    world.pr(2, [("b.txt", "x\n")])
    world.prs[1]["headRefOid"] = "f" * 40
    world.publish()
    code, data, _ = triage(run_cli, world)
    found = rows(data)
    assert code == 3 and "could not be read" in found[1]["reason"] and found[2]["verdict"] == "REWORK"
