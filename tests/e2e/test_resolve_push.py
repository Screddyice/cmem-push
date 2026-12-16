"""resolve --push: new commits go on top of the author's, never over them, and the PR is told once."""
import json
import subprocess

import pytest

from cmem_push import records
from fakes.pr_fakes import pr_world  # noqa: F401
from fakes.resolve_fakes import editing_router  # noqa: F401

LINES = "".join(f"line {n}\n" for n in range(1, 31))
MINE, THEIRS = LINES.replace("line 1\n", "LINE ONE\n", 1), LINES.replace("line 1\n", "line one, reworded\n", 1)
BOTH = LINES.replace("line 1\n", "LINE ONE, reworded\n", 1)
SLUG = "acme/widget"
PLAN = {"reply": "FILES: app.py\napp.py: keep both\nCAUSE: both sides changed line 1"}
SOLVE = {"write": {"app.py": BOTH}}


@pytest.fixture
def world(pr_world, editing_router):
    repo = pr_world.repo
    repo.commit("app.py", LINES, "add app")
    repo.git("push", "-q", "origin", "main")
    pr_world.router = editing_router
    editing_router.steps(PLAN, SOLVE)
    return pr_world


def conflict(world, permission="admin", **over):
    pr = world.pr(7, [("app.py", MINE)], mergeable="CONFLICTING", **over)
    world.repo.commit("app.py", THEIRS, "Reword line one")
    world.repo.git("push", "-q", "origin", "main")
    world.publish(permission=permission)
    world.gh.rule(r"^pr comment 7 --repo acme/widget --body-file -$", "", first=True)
    return pr


def resolve(run_cli, world, *args):
    code, out, err = run_cli("resolve", "--json", "--push", *args, cwd=world.repo.path)
    return code, (json.loads(out) if out.strip() else {}), err


def remote(world, ref):
    world.repo.git("fetch", "-q", "origin")
    return world.repo.git("rev-parse", ref)


def is_ancestor(world, old, new):
    return world.repo.git("merge-base", old, new) == old


def test_push_without_write_permission_is_exit_3_before_any_model_is_asked(run_cli, world):
    conflict(world, permission="read")
    code, data, err = resolve(run_cli, world, "--pr", "7")
    assert code == 3 and "resolve --push needs write permission" in err and world.router.calls() == []


def test_new_commits_go_on_the_prs_own_branch_with_one_comment_and_a_record(run_cli, world):
    pr = conflict(world)
    code, data, err = resolve(run_cli, world, "--pr", "7")
    assert code == 0, err
    row, head = data["prs"][0], remote(world, "origin/pr-7")
    assert (row["state"], row["pushed"], row["new_head"]) == ("finished", "pr-7", head)
    assert head != pr["headRefOid"] and is_ancestor(world, pr["headRefOid"], head), "the author's commits are kept"
    assert remote(world, "origin/main") == world.repo.git("rev-parse", "main"), "the base is never pushed to"
    comment, = world.gh.calls(r"^pr comment")
    bullets = [line for line in comment["stdin"].splitlines() if line.startswith("- ")]
    assert 1 <= len(bullets) <= 3 and "conflict in app.py" in bullets[0] and "both sides changed line 1" in bullets[0]
    assert "Your commits are unchanged" in comment["stdin"]
    last = records.last_pr_action(SLUG, 7)
    assert (last["action"], last["sha"]) == ("finished", head) and data["changed"] == ["pushed 1 commit(s) to pr-7 for #7"]


def test_when_the_author_pushed_meanwhile_their_commits_are_merged_in_not_overwritten(run_cli, world):
    conflict(world)
    world.repo.git("checkout", "-q", "pr-7")
    theirs = world.repo.commit("extra.txt", "from the author\n", "one more from the author")
    world.repo.git("push", "-q", "origin", "pr-7", "HEAD:refs/pull/7/head")
    world.repo.git("checkout", "-q", "main")
    world.gh.rule(r"^pr view 7 --repo acme/widget --json headRefOid$", {"headRefOid": theirs}, first=True)
    code, data, err = resolve(run_cli, world, "--pr", "7")
    assert code == 0, err
    head = remote(world, "origin/pr-7")
    assert is_ancestor(world, theirs, head) and world.repo.git("show", f"{head}:app.py") == BOTH.rstrip("\n")
    assert "pushed meanwhile" in " ".join(data["prs"][0]["notes"])


def test_our_work_is_dropped_when_the_authors_push_already_does_it(run_cli, world):
    conflict(world)
    world.repo.git("checkout", "-q", "pr-7")
    subprocess.run(["git", "merge", "-q", "origin/main"], cwd=world.repo.path, capture_output=True)  # it conflicts
    (world.repo.path / "app.py").write_text(BOTH)
    world.repo.git("commit", "-q", "-am", "Merge main myself")
    theirs = world.repo.git("rev-parse", "HEAD")
    world.repo.git("push", "-q", "origin", "pr-7", "HEAD:refs/pull/7/head")
    world.repo.git("checkout", "-q", "main")
    world.gh.rule(r"^pr view 7 --repo acme/widget --json headRefOid$", {"headRefOid": theirs}, first=True)
    code, data, err = resolve(run_cli, world, "--pr", "7")
    assert code == 0, err
    assert data["prs"][0]["state"] == "nothing" and "already does it" in data["prs"][0]["reason"]
    assert remote(world, "origin/pr-7") == theirs and world.gh.calls(r"^pr comment") == []


def test_a_fork_branch_maintainers_may_edit_is_pushed_to_the_fork(run_cli, world, sandbox, tmp_path):
    fork = tmp_path / "fork.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(fork)], check=True)
    with open(sandbox / ".gitconfig", "a") as fh:
        fh.write(f'[url "{fork}"]\n\tinsteadOf = https://github.com/octo/widget.git\n')
    pr = conflict(world, isCrossRepository=True, maintainerCanModify=True, headRepositoryOwner={"login": "octo"},
                  headRepository={"name": "widget"})
    world.repo.git("push", "-q", str(fork), "pr-7:pr-7")
    code, data, err = resolve(run_cli, world, "--pr", "7")
    assert code == 0 and data["prs"][0]["state"] == "finished", err
    there = subprocess.run(["git", "rev-parse", "pr-7"], cwd=fork, capture_output=True, text=True).stdout.strip()
    assert there == data["prs"][0]["new_head"] and remote(world, "origin/pr-7") == pr["headRefOid"]


def test_a_branch_maintainers_may_not_edit_gets_our_own_branch_and_the_exact_changes(run_cli, world):
    pr = conflict(world, isCrossRepository=True, maintainerCanModify=False)
    code, data, err = resolve(run_cli, world, "--pr", "7")
    row = data["prs"][0]
    assert code == 0 and (row["state"], row["pushed"]) == ("handed", "cmem-push/pr-7"), err
    assert remote(world, "origin/pr-7") == pr["headRefOid"], "their branch is not touched"
    ours = remote(world, "origin/cmem-push/pr-7")
    assert ours == row["new_head"] and is_ancestor(world, pr["headRefOid"], ours), "our branch carries their commits"
    body = world.gh.calls(r"^pr comment")[0]["stdin"]
    assert "cmem-push/pr-7" in body and "conflict in app.py" in body and "maintainers may not edit" in body
    last = records.last_pr_action(SLUG, 7)
    assert last["action"] == "blocked" and "cmem-push/pr-7" in last["note"]


def test_a_pr_that_could_not_be_finished_gets_the_diagnosis_once_and_is_then_left_alone(run_cli, world):
    conflict(world)
    world.router.steps(PLAN, {})
    code, data, _ = resolve(run_cli, world, "--pr", "7")
    assert code == 1 and data["prs"][0]["state"] == "blocked"
    body = world.gh.calls(r"^pr comment")[0]["stdin"]
    assert "both sides changed line 1" in body and "conflict markers are still in app.py" in body
    assert records.last_pr_action(SLUG, 7)["action"] == "blocked"
    code, data, _ = resolve(run_cli, world, "--all")
    assert code == 0 and data["prs"][0]["state"] == "skipped" and len(world.gh.calls(r"^pr comment")) == 1


def test_the_base_branch_is_never_pushed_to(run_cli, world):
    conflict(world, headRefName="main")
    code, data, _ = resolve(run_cli, world, "--pr", "7")
    assert code == 3 and "base or production branch" in data["prs"][0]["reason"]
    assert remote(world, "origin/main") == world.repo.git("rev-parse", "main")


def test_open_gaps_the_model_changed_nothing_for_get_no_finished_comment_and_the_head_is_left(run_cli, world):
    head = world.pr(2, [("f2.txt", "x\n")])["headRefOid"]
    world.publish()
    world.gh.rule(r"^pr comment 2 --repo acme/widget --body-file -$", "", first=True)
    records.add_pr_action(SLUG, 2, head, "triaged", verdict="REWORK", confidence=0.9, note="x.\nGaps:\n1. add a test")
    world.router.steps({"reply": "FILES: none\nCAUSE: looks fine to me"})
    code, data, err = resolve(run_cli, world, "--pr", "2")
    assert code == 3 and data["prs"][0]["state"] == "blocked" and remote(world, "origin/pr-2") == head, err
    comment, = world.gh.calls(r"^pr comment")
    assert "finished on this branch" not in comment["stdin"] and "nothing to change for 1 open gap" in comment["stdin"]
    last = records.last_pr_action(SLUG, 2)
    assert (last["action"], last["sha"]) == ("blocked", head) and "nothing to change for 1 open gap" in last["note"]
    code, data, err = run_cli("resolve", "--json", "--all", cwd=world.repo.path)
    assert data and json.loads(data)["prs"][0]["state"] == "skipped", "that head is not tried again"


def test_all_pushes_a_pr_from_a_renamed_fork_to_that_fork(run_cli, world, sandbox, tmp_path):
    fork = tmp_path / "gadget.git"  # the contributor's fork was renamed from widget to gadget
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(fork)], check=True)
    with open(sandbox / ".gitconfig", "a") as fh:  # any other address on GitHub is a folder that is not there
        fh.write(f'[url "{fork}"]\n\tinsteadOf = https://github.com/octo/gadget.git\n'
                 f'[url "{tmp_path}/not-there/"]\n\tinsteadOf = https://github.com/\n')
    pr = conflict(world, isCrossRepository=True, maintainerCanModify=True, headRepositoryOwner={"login": "octo"},
                  headRepository={"name": "gadget"})
    world.repo.git("push", "-q", str(fork), "pr-7:pr-7")
    unasked = {key: value for key, value in pr.items() if key != "headRepository"}  # gh gives only what is asked for
    world.gh.rule(r"^pr list --repo acme/widget --state open --base main (?!.*headRepository(?!Owner))", [unasked],
                  first=True)
    code, data, err = resolve(run_cli, world, "--all")
    assert code == 0 and data["prs"][0]["state"] == "finished", err
    there = subprocess.run(["git", "rev-parse", "pr-7"], cwd=fork, capture_output=True, text=True).stdout.strip()
    assert there == data["prs"][0]["new_head"] and remote(world, "origin/pr-7") == pr["headRefOid"]


def test_all_still_stops_loudly_on_a_fork_it_cannot_push_to(run_cli, world, sandbox, tmp_path):
    with open(sandbox / ".gitconfig", "a") as fh:
        fh.write(f'[url "{tmp_path}/not-there/"]\n\tinsteadOf = https://github.com/\n')
    pr = conflict(world, isCrossRepository=True, maintainerCanModify=True, headRepositoryOwner={"login": "octo"},
                  headRepository={"name": "gadget"})
    code, data, err = resolve(run_cli, world, "--all")
    row = data["prs"][0]
    assert code == 3 and row["state"] == "error" and "push" in row["reason"] and "not-there/octo/gadget" in row["reason"], err
    assert world.gh.calls(r"^pr comment") == [] and records.last_pr_action(SLUG, 7) is None
    assert remote(world, "origin/pr-7") == pr["headRefOid"]
