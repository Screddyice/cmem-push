"""A squash or a rebase rewrites the commits of what landed, so the pull request stacked on it no
longer sits on the base. stage restacks it with a new commit on its own branch, never a force-push."""
import json
import subprocess

from fakes.stage_fakes import hub  # noqa: F401


def stage(run_cli, hub, *more):
    code, out, err = run_cli("stage", "--repo", hub.repo.path, "--json", *more)
    return code, json.loads(out), err


def origin(hub, *args):
    return hub.repo.git(*args, cwd=hub.repo.origin)


def squash(hub):
    (hub.repo.path / ".cmem-push.json").write_text(json.dumps({"merge": {"method": "squash"}}))


def test_after_a_squash_what_is_stacked_on_it_is_restacked_and_lands_once_its_gates_are_green_again(run_cli, hub):
    squash(hub)
    hub.open(1, files={"a.txt": "one\n"})
    two = hub.open(2, base="feat/1", files={"a.txt": "one\ntwo\n"})
    code, found, err = stage(run_cli, hub)
    assert code == 0, err
    new, staging = hub.tip("feat/2"), hub.tip("staging")
    assert [pr["number"] for pr in found["landed"]] == [1] and found["restacked"] == [{"number": 2, "head": new}]
    assert origin(hub, "rev-list", "--parents", "-n", "1", new).split() == [new, two, staging], \
        "a new commit on top of the old head: the branch was not rewritten"
    assert origin(hub, "diff", "--name-only", staging, new) == "a.txt" and origin(hub, "show", f"{new}:a.txt") == "one\ntwo"
    assert found["skipped"][0]["reasons"] == [
        f"was restacked on staging as {new[:8]} after #1 landed: it lands once its checks and its review are "
        "green on that head"]
    assert hub.pr(2)["base"] == "staging" and hub.pr(2)["state"] == "OPEN"
    assert f"restacked   #2 on staging as {new[:8]}" in err

    hub.status(new, "cmem-push/review", "success", "boss")  # review carried its pass to the new head
    code, found, err = stage(run_cli, hub)
    assert code == 0, err
    assert [(pr["number"], pr["sha"]) for pr in found["landed"]] == [(2, new)] and found["restacked"] == []
    assert origin(hub, "show", f"{hub.tip('staging')}:a.txt") == "one\ntwo"


def test_without_the_restack_github_could_not_merge_it(run_cli, hub):
    """The reason the restack exists: both sides add the same file, so a plain merge conflicts."""
    squash(hub)
    hub.open(1, files={"a.txt": "one\n"})
    two = hub.open(2, base="feat/1", files={"a.txt": "one\ntwo\n"})
    stage(run_cli, hub)
    tried = subprocess.run(["git", "merge-tree", "--write-tree", hub.tip("staging"), two], cwd=hub.repo.origin,
                           capture_output=True, text=True)
    assert tried.returncode == 1 and "a.txt" in tried.stdout


def test_a_restack_that_conflicts_changes_nothing_and_is_left_for_resolve(run_cli, hub):
    squash(hub)
    hub.open(1, files={"b.txt": "x\n"})
    hub.open(2, files={"c.txt": "parent\n"})
    three = hub.open(3, base="feat/2", files={"b.txt": "y\n"})
    code, found, _ = stage(run_cli, hub)
    assert code == 0 and [pr["number"] for pr in found["landed"]] == [1, 2] and found["restacked"] == []
    assert hub.tip("feat/3") == three
    assert found["skipped"][0]["reasons"] == ["cannot be restacked on staging after #2 landed: conflicts in "
                                              "b.txt: left for resolve"]


def test_merge_commits_keep_the_parents_commits_so_nothing_is_restacked(run_cli, hub):
    hub.open(1, files={"a.txt": "one\n"})
    two = hub.open(2, base="feat/1", files={"a.txt": "one\ntwo\n"})
    code, found, _ = stage(run_cli, hub)
    assert code == 0 and [pr["number"] for pr in found["landed"]] == [1, 2]
    assert found["restacked"] == [] and hub.tip("feat/2") == two
