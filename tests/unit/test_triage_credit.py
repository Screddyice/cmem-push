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


def landed_as(repo, fork, mine, author, trailer=""):
    """What credit() says when #7 landed as a commit with this author line. git commit refuses an empty
    author, but a commit object made by another tool can have one."""
    raw = repo.path / "raw-commit"
    raw.write_text(f"tree {repo.git('rev-parse', mine + '^{tree}')}\nparent {fork}\nauthor {author} 1700000000 +0000\n"
                   f"committer Maint <maint@example.invalid> 1700000000 +0000\n\nfix (#7)\n{trailer}")
    commit = repo.git("hash-object", "-t", "commit", "-w", "--literally", str(raw))
    raw.unlink()
    shape = {"base": "main", "fork": fork, "head": mine}
    row = {"landed": {"there": True, "commit": commit, "how": "squash"}, "overlaps": None}
    replaced, how, cited = triage_apply.credit(repo.path, row, shape, {7: shape})
    assert commit[:7] in replaced and commit[:7] in cited
    return how


def test_a_landed_commit_with_an_empty_author_line_is_said_to_name_none(prs):
    assert landed_as(*prs, " <>") == ("That commit has no author name and names no author of this pull request as "
                                      "co-author. You are not credited in it.")


def test_a_co_author_is_not_taken_for_the_author_when_the_author_line_is_empty(prs):
    repo = prs[0]
    me = f"{repo.git('config', 'user.name')} <{repo.git('config', 'user.email')}>"
    assert landed_as(*prs, " <>", f"\nCo-authored-by: {me}\n") == (
        "You are credited as a co-author of that commit (Co-authored-by).")


def test_an_author_with_a_name_and_no_email_is_named(prs):
    assert landed_as(*prs, "Maint <>").startswith("That commit names Maint as its author and no author of this")


def test_two_empty_emails_are_not_the_same_person(prs):
    repo, fork, _ = prs
    repo.git("commit", "-q", "--allow-empty", "--author", "Octo <>", "-m", "a commit without an email")
    assert "You are not credited" in landed_as(repo, fork, repo.git("rev-parse", "HEAD"), "Maint <>")


def test_commits_without_an_email_still_keep_their_author_in_a_replacing_pr(prs):
    repo, fork, _ = prs
    repo.git("checkout", "-q", "-b", "pr-9", fork)
    (repo.path / "app.py").write_text("fixed\n")
    repo.git("add", "app.py")
    repo.git("commit", "-q", "--author", "Octo <>", "-m", "a fix without an email")
    mine = repo.git("rev-parse", "HEAD")
    _, how, _ = credit(repo, fork, mine, repo.commit("more.py", "more\n", "finish the fix"))
    assert how == "Your commits are part of #8, so they keep you as their author."
