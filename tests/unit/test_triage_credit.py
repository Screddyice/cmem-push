"""triage --apply: what a close says about credit when another open PR replaces this one."""
import pytest

from cmem_push import triage_apply

NOT_LANDED = {"there": False, "commit": None, "how": ""}


@pytest.fixture
def prs(git_repo):
    """PR #7 with one commit by the test identity, from main. Returns (repo, fork, head of #7)."""
    fork = git_repo.git("rev-parse", "HEAD")
    git_repo.git("checkout", "-q", "-b", "pr-7")
    return git_repo, fork, git_repo.commit("app.py", "fixed\n", "the contributor's fix")


def credit(repo, fork, mine, other):
    shapes = {7: {"base": "main", "fork": fork, "head": mine},
              8: {"number": 8, "title": "Finish the fix", "fork": fork, "head": other}}
    return triage_apply.credit(repo.path, {"landed": NOT_LANDED, "overlaps": 8}, shapes[7], shapes)


def test_a_replacing_pr_built_on_this_branch_keeps_the_author(prs):
    repo, fork, mine = prs
    repo.git("checkout", "-q", "-b", "pr-8")
    other = repo.commit("more.py", "more\n", "finish the fix")
    assert repo.git("cherry", other, mine) == "", "every commit of #7 is in #8, so git cherry lists none"
    replaced, how, _ = credit(repo, fork, mine, other)
    assert replaced == "Replaced by #8 (Finish the fix)."
    assert how == "Your commits are part of #8, so they keep you as their author."


def test_the_same_change_recommitted_under_another_author_is_not_credit(prs):
    repo, fork, mine = prs
    repo.git("checkout", "-q", "-b", "pr-8", fork)
    (repo.path / "app.py").write_text("fixed\n")
    repo.git("add", "app.py")
    repo.git("commit", "-q", "--author", "Maint <maint@example.invalid>", "-m", "the same fix, by someone else")
    other = repo.git("rev-parse", "HEAD")
    assert repo.git("cherry", other, mine).startswith("-"), "git cherry finds an equal commit"
    _, how, _ = credit(repo, fork, mine, other)
    assert "keep you as their author" not in how and "not credited" in how


def other_fix(repo, fork, message):
    """#8: another fix of the same file, committed by a maintainer. Returns its head."""
    repo.git("checkout", "-q", "-b", "pr-8", fork)
    (repo.path / "app.py").write_text("fixed another way\n")
    repo.git("add", "app.py")
    repo.git("commit", "-q", "--author", "Maint <maint@example.invalid>", "-m", message)
    return repo.git("rev-parse", "HEAD")


def test_a_replacing_pr_without_these_commits_or_their_author_says_so(prs):
    repo, fork, mine = prs
    other = other_fix(repo, fork, "another fix")
    assert repo.git("cherry", other, mine).startswith("+"), "git finds no equal commit in #8"
    _, how, _ = credit(repo, fork, mine, other)
    assert how == ("#8 does not contain your commits and does not name you as an author or co-author, so you are "
                   "not credited there as it stands.")


def test_a_replacing_pr_that_rewrote_the_work_and_names_the_author_is_not_called_uncredited(prs):
    """A squash or rewrite carries no equal commit, but a Co-authored-by line is credit, and the comment
    must not tell the contributor they have none."""
    repo, fork, mine = prs
    me = f"{repo.git('config', 'user.name')} <{repo.git('config', 'user.email')}>"
    other = other_fix(repo, fork, f"another fix\n\nCo-authored-by: {me}")
    assert repo.git("cherry", other, mine).startswith("+"), "git finds no equal commit in #8"
    _, how, _ = credit(repo, fork, mine, other)
    assert how == "#8 does not contain your commits as they are, but it names you as an author or co-author."
