"""After a merge: did the contributor keep the credit? What is compared depends on the merge method."""
from types import SimpleNamespace

from cmem_push import incidents, landing, records

SLUG = "acme/widget"


def branch(repo, name, commits, author="octo"):
    """A branch off main with one commit per (file, author) and back to main. Returns its head."""
    repo.git("checkout", "-q", "-b", name, "main")
    for at, who in enumerate(commits):
        (repo.path / f"{name}-{at}.txt").write_text(f"{at}\n")
        repo.git("add", ".")
        repo.git("commit", "-q", "-m", f"{name} {at}", "--author", f"{who} <{who}@example.invalid>")
    head = repo.git("rev-parse", "HEAD")
    repo.git("checkout", "-q", "main")
    return head


def facts(sha, author="octo"):
    return {"number": 7, "title": "Change 7", "author": author, "sha": sha}


def test_a_merge_commit_whose_second_parent_is_the_checked_head_keeps_the_credit(git_repo):
    head = branch(git_repo, "feat", ["octo"])
    git_repo.git("merge", "-q", "--no-ff", "-m", "Merge pull request #7", head)
    assert landing.credit(git_repo.path, SLUG, facts(head), "merge", git_repo.git("rev-parse", "HEAD")) == ""


def test_a_merge_that_came_out_as_one_plain_commit_or_merged_another_head_is_a_mismatch(git_repo):
    head, other = branch(git_repo, "feat", ["octo"]), branch(git_repo, "other", ["octo"])
    git_repo.git("merge", "-q", "--squash", head)
    git_repo.git("commit", "-q", "-m", "squashed")
    plain = git_repo.git("rev-parse", "HEAD")
    assert landing.credit(git_repo.path, SLUG, facts(head), "merge", plain) == (
        f"{plain[:8]} is not a merge commit, so the commits of the checked head {head[:8]} did not land unchanged")
    git_repo.git("merge", "-q", "--no-ff", "-m", "Merge other", other)
    merged = git_repo.git("rev-parse", "HEAD")
    assert landing.credit(git_repo.path, SLUG, facts(head), "merge", merged) == (
        f"{merged[:8]} merged {other[:8]}, not the checked head {head[:8]}")


def test_a_squash_commit_must_be_credited_to_the_pull_requests_author(git_repo, fake_gh):
    commit = git_repo.git("rev-parse", "HEAD")
    fake_gh.rule(rf"^api repos/acme/widget/commits/{commit}$", {"sha": commit, "author": {"login": "Octo"}}, times=1)
    fake_gh.rule(rf"^api repos/acme/widget/commits/{commit}$", {"sha": commit, "author": {"login": "mallory"}}, times=1)
    fake_gh.rule(rf"^api repos/acme/widget/commits/{commit}$", {"sha": commit, "author": None})
    assert landing.credit(git_repo.path, SLUG, facts("a" * 40), "squash", commit) == "", "logins ignore letter case"
    assert landing.credit(git_repo.path, SLUG, facts("a" * 40), "squash", commit) == (
        f"the squash commit {commit[:8]} is credited to mallory, not to octo")
    assert landing.credit(git_repo.path, SLUG, facts("a" * 40), "squash", commit) == (
        f"the squash commit {commit[:8]} is credited to no GitHub account, not to octo")


def test_a_bot_is_the_same_author_under_both_of_its_names(git_repo, fake_gh):
    commit = git_repo.git("rev-parse", "HEAD")
    fake_gh.rule(rf"^api repos/acme/widget/commits/{commit}$", {"sha": commit, "author": {"login": "dependabot[bot]"}})
    assert landing.credit(git_repo.path, SLUG, facts("a" * 40, "app/dependabot"), "squash", commit) == ""
    assert "not to app/renovate" in landing.credit(git_repo.path, SLUG, facts("a" * 40, "app/renovate"), "squash", commit)
    assert landing.credit(git_repo.path, SLUG, facts("a" * 40, "dependabot"), "squash", commit), "a person of that name"


def test_a_rebase_keeps_the_credit_when_each_new_commit_has_the_author_of_the_one_it_came_from(git_repo):
    head = branch(git_repo, "feat", ["octo", "pat"])
    git_repo.commit("later.txt", "later\n", "the base moved on")
    for commit in git_repo.git("rev-list", "--reverse", f"main..{head}").split():
        git_repo.git("cherry-pick", commit)
    assert landing.credit(git_repo.path, SLUG, facts(head), "rebase", git_repo.git("rev-parse", "HEAD")) == ""


def test_a_rebase_that_changed_an_author_or_the_number_of_commits_is_a_mismatch(git_repo):
    head = branch(git_repo, "feat", ["octo", "pat"])
    first, second = git_repo.git("rev-list", "--reverse", f"main..{head}").split()
    git_repo.commit("later.txt", "later\n", "the base moved on")  # so no picked commit keeps its id
    git_repo.git("cherry-pick", first)
    git_repo.git("cherry-pick", "-n", second)
    git_repo.git("commit", "-q", "-m", "feat 1", "--author", "octo <octo@example.invalid>")
    swapped = git_repo.git("rev-parse", "HEAD")
    assert landing.credit(git_repo.path, SLUG, facts(head), "rebase", swapped) == (
        "commit 2 of 2 landed with the author octo, but the pull request's commit was by pat")
    git_repo.git("reset", "-q", "--hard", "HEAD~2")
    git_repo.git("merge", "-q", "--squash", head)
    git_repo.git("commit", "-q", "-m", "all in one", "--author", "octo <octo@example.invalid>")
    one = git_repo.git("rev-parse", "HEAD")
    assert landing.credit(git_repo.path, SLUG, facts(head), "rebase", one).startswith(
        "commit 1 of 2 landed with the author Test")


def test_the_head_is_fetched_to_a_ref_of_its_own_and_a_head_that_moved_is_named(git_repo):
    head = branch(git_repo, "feat", ["octo"])
    git_repo.git("push", "-q", "origin", f"{head}:refs/pull/7/head")
    assert landing.fetch_head(git_repo.path, facts(head)) == ""
    assert git_repo.git("rev-parse", "refs/cmem-push/pr/7") == head
    assert git_repo.git("rev-parse", "HEAD") != head, "the head is never checked out"
    assert landing.fetch_head(git_repo.path, facts("a" * 40)) == f"its head moved to {head[:8]} after it was checked"


def test_commits_that_reached_the_base_unchanged_keep_the_credit_whatever_was_asked_for(git_repo):
    head = branch(git_repo, "feat", ["octo", "pat"])
    git_repo.git("merge", "-q", "--ff-only", head)
    assert landing.credit(git_repo.path, SLUG, facts(head), "rebase", git_repo.git("rev-parse", "HEAD")) == ""


CFG = SimpleNamespace(base="staging", merge=SimpleNamespace(method="merge"))


def incident(git_repo, fake_gh, state="MERGED", commit=None):
    records.add_pr_action(SLUG, 7, "a" * 40, "incident", note="landed on staging as abc, but something")
    fake_gh.rule(r"^pr view 7 .*--json state,mergeCommit,author,headRefOid$", {
        "state": state, "mergeCommit": {"oid": commit} if commit else None, "author": {"login": "octo"},
        "headRefOid": "a" * 40})


def test_an_incident_whose_commit_was_taken_off_the_base_is_closed(git_repo, fake_gh):
    incident(git_repo, fake_gh, commit="b" * 40)
    assert incidents.recheck(git_repo.path, SLUG, CFG) == ([], [{"number": 7, "why": "bbbbbbbb is no longer on staging"}])
    assert records.open_incidents(SLUG) == []
    assert records.last_pr_action(SLUG, 7)["note"] == "incident closed: bbbbbbbb is no longer on staging"


def test_an_incident_on_a_pull_request_github_does_not_show_as_merged_stays_open_as_written(git_repo, fake_gh):
    incident(git_repo, fake_gh, state="CLOSED")
    assert incidents.recheck(git_repo.path, SLUG, CFG) == (
        [{"number": 7, "commit": None, "reason": "landed on staging as abc, but something"}], [])
    assert [row["pr"] for row in records.open_incidents(SLUG)] == [7]


def test_an_incident_still_on_the_base_with_the_credit_still_wrong_stays_open(git_repo, fake_gh):
    commit = git_repo.git("rev-parse", "origin/staging")
    incident(git_repo, fake_gh, commit=commit)
    still, closed = incidents.recheck(git_repo.path, SLUG, CFG)
    assert closed == [] and still == [{"number": 7, "commit": commit, "reason": (
        f"{commit[:8]} is not a merge commit, so the commits of the checked head aaaaaaaa did not land unchanged")}]


def test_with_no_incident_nothing_is_fetched_or_asked(git_repo, fake_gh):
    git_repo.git("remote", "set-url", "origin", "/nonexistent")
    assert incidents.recheck(git_repo.path, SLUG, CFG) == ([], []) and fake_gh.calls() == []


def seen(state="failure", description="incident on #7: the squash commit abc is credited to mallory, not to octo"):
    return {"state": state, "creator": "boss", "description": description, "ignored": [], "unchecked": []}


def test_an_incident_on_the_staging_status_is_written_into_a_ledger_that_never_saw_it(sandbox):
    incidents.adopt(SLUG, seen(), "f" * 40)
    rows = records.open_incidents(SLUG)
    assert [(row["pr"], row["sha"], row["note"]) for row in rows] == [
        (7, "", "from the status on ffffffff: incident on #7: the squash commit abc is credited to mallory, not to octo")]
    incidents.adopt(SLUG, seen(), "f" * 40)
    assert len(records.pr_actions(SLUG)) == 1, "one it already has is not written twice"


def test_a_status_that_is_no_incident_or_one_this_ledger_closed_is_not_taken_up(sandbox):
    incidents.adopt(SLUG, seen(state="success"), "f" * 40)
    incidents.adopt(SLUG, seen(description="deploy.staging failed: timeout"), "f" * 40)
    incidents.adopt(SLUG, seen(state=None, description=""), "f" * 40)
    records.add_pr_action(SLUG, 7, "a" * 40, "landed", note="incident closed: the credit is right now")
    incidents.adopt(SLUG, seen(), "f" * 40)
    assert records.open_incidents(SLUG) == [] and len(records.pr_actions(SLUG)) == 1
