"""restack.onto against a throwaway origin: what it refuses, and that a refusal changes nothing."""
from cmem_push import restack


def setup(repo):
    """origin: staging holds S (the parent, squashed). feat/1 is the parent P, feat/2 the child C on top of it."""
    repo.git("checkout", "-q", "-b", "feat/1", "origin/staging")
    parent = repo.commit("a.txt", "one\n", "parent")
    repo.git("checkout", "-q", "-b", "feat/2")
    child = repo.commit("a.txt", "one\ntwo\n", "child")
    repo.git("checkout", "-q", "-b", "landed", "origin/staging")
    repo.git("merge", "-q", "--squash", parent)
    repo.git("commit", "-q", "-m", "parent, squashed")
    repo.git("push", "-q", "origin", "landed:staging", "feat/1", "feat/2", f"{parent}:refs/pull/1/head",
             f"{child}:refs/pull/2/head")
    repo.git("checkout", "-q", "main")
    repo.git("fetch", "-q", "origin")
    return ({"number": 1, "sha": parent, "head": "feat/1"}, {"number": 2, "sha": child, "head": "feat/2"})


def tip(repo, branch):
    return repo.git("rev-parse", f"refs/heads/{branch}", cwd=repo.origin)


def test_a_restack_is_needed_only_when_the_parents_commits_are_not_on_the_base(git_repo):
    parent, child = setup(git_repo)
    assert restack.needed(git_repo.path, parent["sha"], "origin/staging") is True
    assert restack.needed(git_repo.path, git_repo.git("rev-parse", "origin/main"), "origin/staging") is False


def test_the_new_head_sits_on_the_old_head_and_the_base_tip(git_repo):
    parent, child = setup(git_repo)
    new, why = restack.onto(git_repo.path, child, parent, "staging")
    assert why == "" and tip(git_repo, "feat/2") == new
    assert git_repo.git("rev-list", "--parents", "-n", "1", new).split()[1:] == [child["sha"], tip(git_repo, "staging")]
    assert git_repo.git("log", "-1", "--format=%s", new) == "Restack on staging after #1 landed"


def test_a_head_that_moved_since_it_was_checked_is_not_restacked(git_repo):
    parent, child = setup(git_repo)
    stale = {**child, "sha": parent["sha"]}
    assert restack.onto(git_repo.path, stale, parent, "staging") == (
        None, f"cannot be restacked: #2: its head moved to {child['sha'][:8]} after it was checked")
    assert tip(git_repo, "feat/2") == child["sha"]


def test_a_branch_someone_pushed_to_meanwhile_is_not_overwritten(git_repo):
    parent, child = setup(git_repo)
    git_repo.git("checkout", "-q", "feat/2")
    later = git_repo.commit("late.txt", "late\n", "pushed meanwhile")
    git_repo.git("push", "-q", "origin", "feat/2:feat/2")  # the branch moved, refs/pull/2/head is the checked commit
    git_repo.git("checkout", "-q", "main")
    new, why = restack.onto(git_repo.path, child, parent, "staging")
    assert new is None and why.startswith("could not be restacked on staging: git push") and tip(git_repo, "feat/2") == later
