"""resolve through the real CLI, without --push: the result stays in the worktree and is reported."""
import json
from pathlib import Path

import pytest

from cmem_push import records
from fakes.pr_fakes import pr_world  # noqa: F401
from fakes.resolve_fakes import editing_router  # noqa: F401

LINES = "".join(f"line {n}\n" for n in range(1, 31))
MINE, THEIRS = LINES.replace("line 1\n", "LINE ONE\n", 1), LINES.replace("line 1\n", "line one, reworded\n", 1)
BOTH = LINES.replace("line 1\n", "LINE ONE, reworded\n", 1)
SLUG = "acme/widget"
PLAN = {"reply": "FILES: app.py\napp.py: keep the capitals and the new wording\nCAUSE: both sides changed line 1"}
WRITES = r"^pr (comment|close|edit|merge|create)|^label |^api (?!graphql ).*(--method|-X) (POST|PATCH|PUT|DELETE)"


@pytest.fixture
def world(pr_world, editing_router):
    repo = pr_world.repo
    repo.commit("app.py", LINES, "add app")
    repo.commit("dist/out.js", "built v1\n", "build")
    repo.git("push", "-q", "origin", "main")
    pr_world.router = editing_router
    return pr_world


def conflict(world):
    pr = world.pr(7, [("app.py", MINE)], mergeable="CONFLICTING")
    world.repo.commit("app.py", THEIRS, "Reword line one")
    world.repo.git("push", "-q", "origin", "main")
    return pr


def resolve(run_cli, world, *args, env=None):
    code, out, err = run_cli("resolve", "--json", *args, cwd=world.repo.path, env=env)
    return code, (json.loads(out) if out.strip() else {}), err


def rows(data):
    return {row["pr"]: row for row in data["prs"]}


def test_a_conflicted_pr_is_finished_in_the_worktree_and_nothing_is_pushed(run_cli, world):
    pr = conflict(world)
    world.publish()
    world.router.steps(PLAN, {"write": {"app.py": BOTH}})
    code, data, err = resolve(run_cli, world, "--pr", "7")
    assert code == 0, err
    row = rows(data)[7]
    assert (row["state"], row["head"], row["kinds"]) == ("finished", pr["headRefOid"], ["merge"])
    tree = Path(row["worktree"])
    assert (tree / "app.py").read_text() == BOTH and row["new_head"] != pr["headRefOid"]
    assert row["would_push"] == f"{row['new_head'][:7]} to pr-7" and "would push" in err and "#7" in err
    assert len(row["commits"]) == 1 and row["commits"][0].startswith("Merge")
    assert world.repo.git("rev-parse", "origin/pr-7") == pr["headRefOid"], "nothing is pushed without --push"
    assert world.gh.calls(WRITES) == [] and data["changed"] == []
    assert [r["verified"] for r in records.resolutions(SLUG)] == [1] and records.pr_actions(SLUG) == []
    assert world.repo.git("status", "--porcelain") == "" and world.repo.git("branch", "--show-current") == "main"


def test_all_works_only_on_prs_that_cannot_land_as_they_are(run_cli, world):
    heads = {n: world.pr(n, [(f"f{n}.txt", "x\n")])["headRefOid"] for n in (1, 2, 3, 4)}
    world.publish()
    records.add_pr_action(SLUG, 2, heads[2], "triaged", verdict="REWORK", confidence=0.9,
                          note="no test.\nGaps:\n1. add a test for f2")
    records.add_pr_action(SLUG, 3, heads[3], "blocked", note="could not be finished")
    review = records.add_review(SLUG, 4, heads[4], "codex", findings=["[blocking] f4 leaks the token", "[minor] typo"])
    records.set_finding_outcome(records.add_findings(review, ["[blocking] disputed one"])[0], "dismissed", "disputed: no")
    plan, solve = {"reply": "FILES: t.txt\nCAUSE: c"}, {"write": {"t.txt": "t\n"}}
    world.router.steps(plan, solve, plan, solve)
    code, data, err = resolve(run_cli, world, "--all")
    found = rows(data)
    assert code == 0, err
    assert [found[n]["state"] for n in (1, 2, 3, 4)] == ["nothing", "finished", "skipped", "finished"]
    assert "blocked" in found[3]["reason"] and "nothing to finish" in found[1]["reason"]
    briefs = [call["stdin"] for call in world.router.calls()]
    assert "1. add a test for f2" in briefs[0] and "1. f4 leaks the token" in briefs[2]
    assert "typo" not in briefs[2] and "disputed one" not in briefs[2], "only open blocking findings are gaps"
    assert found[2]["kinds"] == ["gaps"] and found[2]["commits"] == ["Finish #2: add a test for f2"]


def test_generated_files_are_restored_and_checked_with_the_model(run_cli, world):
    world.pr(7, [("src/app.ts", "source\n"), ("dist/out.js", "built by the PR\n")])
    world.publish()
    (world.repo.path / ".cmem-push.json").write_text(json.dumps({"paths": {"generated": ["dist/**"]}}))
    world.router.steps({"reply": "FILES: none\nCAUSE: the source already has the edit"})
    code, data, err = resolve(run_cli, world, "--all")
    row = rows(data)[7]
    assert code == 0 and row["state"] == "finished" and row["restored"] == ["dist/out.js"], err
    assert row["commits"] == ["Restore generated files from the base"]
    assert "dist/out.js is generated" in world.router.calls()[0]["stdin"]


def test_a_pr_that_cannot_be_finished_is_blocked_with_the_diagnosis_exit_1(run_cli, world):
    conflict(world)
    world.publish()
    world.router.steps(PLAN, {})
    code, data, err = resolve(run_cli, world, "--pr", "7")
    row = rows(data)[7]
    assert code == 1 and row["state"] == "blocked" and row["attempts"] == 2
    assert "both sides changed line 1" in row["diagnosis"] and "conflict markers are still in app.py" in row["failures"][0]
    assert world.gh.calls(WRITES) == [] and records.pr_actions(SLUG) == [], "without --push nothing is posted or recorded"
    assert "blocked" in err and len(records.resolutions(SLUG)) == 2


def test_a_protected_pr_is_not_worked_on(run_cli, world):
    conflict(world)
    world.pr(8, [("onboarding/step.md", "hi\n")], mergeable="CONFLICTING")
    world.publish()
    (world.repo.path / ".cmem-push.json").write_text(json.dumps(
        {"paths": {"protected": [{"glob": "onboarding/**", "why": "kept in-house", "owners": ["maint"]}]}}))
    code, data, err = resolve(run_cli, world, "--pr", "8")
    assert code == 0 and rows(data)[8]["state"] == "skipped" and "protected path" in rows(data)[8]["reason"]
    assert world.router.calls() == []


def test_no_router_is_exit_3_and_the_other_prs_are_not_tried(run_cli, world, sandbox):
    conflict(world)
    world.pr(8, [("app.py", MINE.replace("line 2\n", "LINE TWO\n"))], mergeable="CONFLICTING")
    world.publish()
    code, data, err = resolve(run_cli, world, "--all", env={"CMEM_PUSH_ROUTER": str(sandbox / "no-router")})
    assert code == 3 and [row["state"] for row in data["prs"]] == ["error", "error"]
    assert "router" in data["prs"][0]["reason"] and "not tried" in data["prs"][1]["reason"]


def test_usage_errors_are_exit_2(run_cli, world):
    world.pr(7, [("a.txt", "a\n")], state="CLOSED")
    world.publish()
    assert resolve(run_cli, world)[0] == 2
    assert resolve(run_cli, world, "--pr", "7", "--all")[0] == 2
    code, _, err = resolve(run_cli, world, "--pr", "7")
    assert code == 2 and "not open" in err


def test_a_model_that_changes_nothing_for_open_gaps_has_not_finished_the_pr_exit_3(run_cli, world):
    head = world.pr(2, [("f2.txt", "x\n")])["headRefOid"]
    world.publish()
    records.add_pr_action(SLUG, 2, head, "triaged", verdict="REWORK", confidence=0.9,
                          note="no test.\nGaps:\n1. add a test for f2\n2. say what f2 is for")
    world.router.steps({"reply": "FILES: none\nCAUSE: looks fine to me"})
    code, data, err = resolve(run_cli, world, "--pr", "2")
    row = rows(data)[2]
    assert code == 3 and row["state"] == "blocked" and row["new_head"] is None, err
    assert row["reason"] == "the model found nothing to change for 2 open gaps" and "finished" not in err
    assert world.gh.calls(WRITES) == [] and len(world.router.calls()) == 1, "no solver for a plan that names no file"


def test_all_own_works_only_on_our_own_branches(run_cli, world):
    over = {1: {}, 2: {"isCrossRepository": True}, 3: {"isDraft": True}}
    heads = {n: world.pr(n, [(f"f{n}.txt", "x\n")], **over[n])["headRefOid"] for n in over}
    world.publish()
    for n, head in heads.items():
        records.add_pr_action(SLUG, n, head, "triaged", verdict="REWORK", confidence=0.9,
                              note=f"no test.\nGaps:\n1. add a test for f{n}")
    world.router.steps({"reply": "FILES: t.txt\nCAUSE: c"}, {"write": {"t.txt": "t\n"}})
    code, data, err = resolve(run_cli, world, "--all", "--own")
    found = rows(data)
    assert code == 0, err
    assert [found[n]["state"] for n in (1, 2, 3)] == ["finished", "skipped", "skipped"]
    assert "not one of ours" in found[2]["reason"] and "not one of ours" in found[3]["reason"]
    assert len(world.router.calls()) == 2, "only #1 went to a model"
    assert resolve(run_cli, world, "--pr", "1", "--own")[0] == 2, "--own goes with --all"
