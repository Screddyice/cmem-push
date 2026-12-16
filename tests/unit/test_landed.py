import pytest

from cmem_push import landed


def pr(number, part, base="staging", **more):
    return {"number": number, "url": f"https://github.com/acme/widget/pull/{number}", "state": "MERGED", "baseRefName": base,
            "headRefName": f"feat-part-{part}", "isCrossRepository": False, "mergeCommit": {"oid": "a" * 40}, **more}


def test_parts_go_up_to_the_first_one_that_did_not_land(fake_gh):
    fake_gh.rule(r"pr list .*--state merged --head feat-part-1 ", [pr(3, 1), pr(21, 1)])
    fake_gh.rule(r"pr list .*--head feat-part-2 ", [pr(22, 2)])
    fake_gh.rule(r"pr list", [])
    found = landed.parts("acme/widget", "feat", "staging")
    assert [(part["number"], part["pull_request"]) for part in found] == [(1, 21), (2, 22)], "the newest use of the name"
    assert len(fake_gh.calls("pr list")) == 3


@pytest.mark.parametrize("other", [pr(21, 1, base="main"), pr(21, 1, isCrossRepository=True), pr(21, 1, state="OPEN"),
                                   pr(21, 10)])
def test_a_pull_request_that_is_not_this_part_landing_in_the_base_does_not_count(fake_gh, other):
    fake_gh.rule(r"pr list", [other])
    assert landed.parts("acme/widget", "feat", "staging") == []


def test_the_branch_has_to_hold_what_landed(git_repo):
    base = git_repo.git("rev-parse", "main")
    git_repo.git("checkout", "-q", "-b", "feat")
    head = git_repo.commit("a.txt", "a\n", "work")
    git_repo.git("checkout", "-q", "main")
    squash = git_repo.commit("a.txt", "a\n", "work (#21)")
    for commit in (squash, "", "b" * 40):
        with pytest.raises(Exception) as stopped:
            landed.require(git_repo.path, "feat", "staging", head, [{"number": 1, "pull_request": 21, "commit": commit}])
        assert stopped.value.exit_code == 3 and "#21" in str(stopped.value) and "git merge origin/staging" in str(stopped.value)
    landed.require(git_repo.path, "feat", "staging", head, [{"number": 1, "pull_request": 21, "commit": base}])
    landed.require(git_repo.path, "feat", "staging", head, [])
