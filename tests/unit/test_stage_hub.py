"""The stand-in GitHub the stage and promote tests run against has to behave like the real one where it
matters: heads come from git, a merge really moves the base, and a head that moved is refused."""
import pytest

from cmem_push import gh, staging
from fakes.stage_fakes import GREEN, hub  # noqa: F401

SLUG = "acme/widget"


def test_an_opened_pull_request_is_listed_with_its_real_head_checks_and_review_status(hub):
    sha = hub.open(1, labels=["bug"])
    listed = gh.pr_list(SLUG, fields=staging.PR_FIELDS)
    assert [(pr["number"], pr["headRefOid"], pr["baseRefName"], pr["mergeable"]) for pr in listed] == [
        (1, sha, "staging", "MERGEABLE")]
    assert listed[0]["labels"] == [{"name": "bug"}] and listed[0]["author"] == {"login": "octo"}
    assert gh.check_runs(SLUG, sha) == GREEN
    assert [(s["context"], s["state"], s["creator"]) for s in gh.statuses(SLUG, sha)] == [
        ("cmem-push/review", "success", "boss")]
    assert gh.permission(SLUG, "boss") == "admin" and gh.current_user() == "ci"


def test_a_merge_really_moves_the_base_and_closes_the_pull_request(hub):
    before, sha = hub.tip("staging"), hub.open(1)
    gh.pr_merge(SLUG, 1, sha, "merge")
    tip = hub.tip("staging")
    assert hub.repo.git("rev-list", "--parents", "-n", "1", tip, cwd=hub.repo.origin).split() == [tip, before, sha]
    assert gh.pr_view(SLUG, 1, "state,mergeCommit") == {"state": "MERGED", "mergeCommit": {"oid": tip}}
    assert gh.pr_list(SLUG) == []


def test_a_head_that_moved_a_conflict_and_a_second_merge_are_refused(hub):
    old = hub.open(1, files={"README.md": "one\n"})
    hub.open(2, files={"README.md": "two\n"})
    new = hub.commit(1, {"more.txt": "more\n"})
    with pytest.raises(gh.GhError, match="Head branch was modified"):
        gh.pr_merge(SLUG, 1, old, "merge")
    gh.pr_merge(SLUG, 1, new, "squash")
    assert gh.pr_mergeable(SLUG, 2) == "CONFLICTING", "mergeable is worked out with git, not assumed"
    with pytest.raises(gh.GhError, match="not mergeable"):
        gh.pr_merge(SLUG, 2, gh.pr_view(SLUG, 2, "headRefOid")["headRefOid"], "merge")
    with pytest.raises(gh.GhError, match="already merged"):
        gh.pr_merge(SLUG, 1, new, "squash")


def test_a_status_is_kept_with_who_set_it_and_a_failure_can_be_asked_for(hub):
    sha = hub.open(1, review=None)
    gh.set_status(SLUG, sha, "cmem-push/staging", "success", "smoke passed")
    assert [(s["context"], s["state"], s["creator"], s["description"]) for s in gh.statuses(SLUG, sha)] == [
        ("cmem-push/staging", "success", "ci", "smoke passed")]
    hub.set(fail=[{"match": r"^pr comment", "stderr": "gh: locked", "times": 1}])
    with pytest.raises(gh.GhError, match="locked"):
        gh.pr_comment(SLUG, 1, "hello")
    gh.pr_comment(SLUG, 1, "hello")
    assert hub.state()["comments"] == {"1": ["hello"]} and len(hub.calls(r"^pr comment")) == 2


def test_the_head_follows_the_head_branch_and_the_base_can_be_changed(hub):
    old = hub.open(1, base="main")
    hub.repo.git("checkout", "-q", "feat/1")
    new = hub.repo.commit("more.txt", "more\n", "pushed to the branch only")
    hub.repo.git("push", "-q", "origin", "feat/1")
    hub.repo.git("checkout", "-q", "main")
    assert gh.pr_view(SLUG, 1, "headRefOid,baseRefName") == {"headRefOid": new, "baseRefName": "main"} and new != old
    assert hub.repo.git("rev-parse", "refs/pull/1/head", cwd=hub.repo.origin) == new
    gh.run(["pr", "edit", "1", "--repo", SLUG, "--base", "staging"])
    assert gh.pr_view(SLUG, 1, "baseRefName") == {"baseRefName": "staging"}


def test_a_commit_knows_the_pull_request_it_came_from(hub):
    sha = hub.open(1)
    gh.pr_merge(SLUG, 1, sha, "merge")
    assert gh.api(f"repos/{SLUG}/commits/{hub.tip('staging')}/pulls") == [{"number": 1}]
    assert gh.api(f"repos/{SLUG}/commits/{hub.tip('main')}/pulls") == []
