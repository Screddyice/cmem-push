"""The merge call and what follows it."""
import pytest

from cmem_push import CmemError, gh, landing

SLUG = "acme/widget"
SHA = "a" * 40
FACTS = {"number": 7, "title": "Fix the cache", "author": "octo", "sha": SHA}


def test_the_merge_is_pinned_to_the_checked_head_with_the_given_method(fake_gh):
    fake_gh.rule(r"^pr merge")
    for method in ("merge", "squash", "rebase"):
        landing.merge(SLUG, FACTS, method)
    assert [call["argv"] for call in fake_gh.calls()] == [
        ["pr", "merge", "7", "--repo", SLUG, f"--{method}", "--match-head-commit", SHA]
        for method in ("merge", "squash", "rebase")]


def test_a_squash_title_is_built_from_the_format_and_other_methods_ignore_it(fake_gh):
    fake_gh.rule(r"^pr merge")
    landing.merge(SLUG, FACTS, "squash", "{title} (#{number})")
    landing.merge(SLUG, FACTS, "merge", "{title} (#{number})")
    assert fake_gh.calls()[0]["argv"][-2:] == ["--subject", "Fix the cache (#7)"]
    assert "--subject" not in fake_gh.calls()[1]["argv"] and "--admin" not in fake_gh.calls()[0]["argv"]


@pytest.mark.parametrize("template", ["{title} {branch}", "{0}", "{title", "{title.__class__}"])
def test_a_title_format_with_anything_but_the_three_names_is_a_config_error(fake_gh, template):
    with pytest.raises(CmemError) as caught:
        landing.merge(SLUG, FACTS, "squash", template)
    assert caught.value.exit_code == 2 and "merge.subject" in str(caught.value) and fake_gh.calls() == []


@pytest.mark.parametrize("facts", [{**FACTS, "sha": "abc123"}, {**FACTS, "title": "-rf"}])
def test_a_short_sha_or_a_title_gh_would_read_as_a_flag_is_refused(fake_gh, facts):
    with pytest.raises(gh.GhError):
        landing.merge(SLUG, facts, "squash", "{title}")
    assert fake_gh.calls() == []


def test_the_landed_commit_is_read_from_the_merged_pull_request(fake_gh):
    fake_gh.rule(r"^pr view 7 .*--json state,mergeCommit$", {"state": "MERGED", "mergeCommit": {"oid": "b" * 40}})
    assert landing.landed_commit(SLUG, 7) == "b" * 40


def test_a_pull_request_github_has_not_merged_yet_has_no_landed_commit(fake_gh):
    fake_gh.rule(r"^pr view 7", {"state": "OPEN", "mergeCommit": None})
    assert landing.landed_commit(SLUG, 7) is None


def test_merged_without_a_commit_is_an_answer_that_cannot_be_used(fake_gh):
    fake_gh.rule(r"^pr view 7", {"state": "MERGED", "mergeCommit": None})
    with pytest.raises(gh.GhError):
        landing.landed_commit(SLUG, 7)


def test_the_comment_says_staging_and_the_next_promotion_or_just_the_branch_when_there_is_one_branch():
    two = landing.comment("staging", "main", "c" * 40)
    assert "on staging (`staging`)" in two and "next promotion to `main`" in two and "cccccccc" in two
    one = landing.comment("main", "main", "c" * 40)
    assert "`main`" in one and "promotion" not in one
    assert "release" not in (one + two).lower()
