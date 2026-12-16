"""carrying.py: a verdict belongs to the change it was given for, and is taken to a new head only from a trusted status."""
import pytest

from cmem_push import carrying, config, records, reviewing

OLD, OLDER, NEW, HASH = "a" * 40, "b" * 40, "c" * 40, "0123456789abcdef"


def forced(*shas):
    return {"data": {"repository": {"pullRequest": {"timelineItems": {"nodes": [
        {"beforeCommit": {"oid": sha} if sha else None} for sha in shas]}}}}}


def status(state="success", description=f"passed: ok diff:{HASH}", creator="octo", context="cmem-push/review", at=""):
    return {"context": context, "state": state, "description": description, "creator": {"login": creator},
            "created_at": at}


@pytest.fixture
def cfg(git_repo):
    return config.load(git_repo.path)


def test_earlier_heads_come_from_the_ledger_and_from_force_pushes_newest_first(fake_gh):
    fake_gh.rule(r"^api graphql", forced(OLDER, None, OLD))
    records.add_review("acme/widget", 7, OLDER, "codex", findings=[])
    records.add_review("acme/widget", 7, NEW, "codex", findings=[])
    records.add_review("acme/widget", 8, "d" * 40, "codex", findings=[])
    assert carrying.earlier_heads("acme/widget", 7, NEW, reviewing.Run()) == [OLD, OLDER]
    call = fake_gh.calls("graphql")[0]["argv"]
    assert "owner=acme" in call and "number=7" in call


def test_when_github_cannot_list_the_force_pushes_the_ledger_is_used_and_the_run_says_so(fake_gh):
    fake_gh.rule(r"^api graphql", stderr="HTTP 502", code=1)
    records.add_review("acme/widget", 7, OLD, "codex", findings=[])
    run = reviewing.Run()
    assert carrying.earlier_heads("acme/widget", 7, NEW, run) == [OLD]
    assert run.notes == ["could not read the pull request's force pushes from GitHub, so only the commits "
                         "below this head and heads in the ledger were checked for an earlier verdict"]


def test_a_pass_is_carried_from_an_earlier_head_with_the_same_diff_and_a_trusted_creator(cfg, fake_gh):
    fake_gh.rule(r"^api graphql", forced(OLDER, OLD))
    fake_gh.rule(rf"commits/{OLD}/statuses", [status(context="ci"), status("failure", "failed: x diff:eeeeeeeeeeeeeeee"),
                                              status(description="passed: ok diff:ffffffffffffffff")])
    fake_gh.rule(rf"commits/{OLDER}/statuses", [status()])
    fake_gh.rule(r"collaborators/octo/permission", {"permission": "admin"})
    assert carrying.find("acme/widget", cfg, reviewing.Run(), 7, NEW, HASH) == (OLDER, "pass")
    assert carrying.find("acme/widget", cfg, reviewing.Run(), 7, NEW, "f" * 16) is None, "a newer failure hides an older pass"


@pytest.mark.parametrize("permission, trusted, carried", [("write", [], False), ("write", ["octo"], True),
                                                          ("maintain", [], False), ("admin", [], True)])
def test_only_a_status_stage_would_trust_is_carried(git_repo, fake_gh, permission, trusted, carried):
    (git_repo.path / ".cmem-push.json").write_text('{"review": {"trusted_reviewers": %s}}' % str(trusted).replace("'", '"'))
    fake_gh.rule(r"^api graphql", forced(OLD))
    fake_gh.rule(rf"commits/{OLD}/statuses", [status()])
    fake_gh.rule(r"collaborators/octo/permission", {"permission": permission})
    run = reviewing.Run()
    found = carrying.find("acme/widget", config.load(git_repo.path), run, 7, NEW, HASH)
    assert (found == (OLD, "pass")) is carried
    assert run.notes == ([] if carried else [f"a pass on {OLD[:12]} with the same diff was not carried: its status was "
                                             "set by octo, who is neither an admin nor in review.trusted_reviewers"])


def test_a_head_github_no_longer_has_and_a_creator_whose_permission_cannot_be_read_carry_nothing(cfg, fake_gh):
    fake_gh.rule(r"^api graphql", forced(OLDER, OLD))
    fake_gh.rule(rf"commits/{OLD}/statuses", stderr="HTTP 422: No commit found", code=1)
    fake_gh.rule(rf"commits/{OLDER}/statuses", [status(creator="")])
    assert carrying.find("acme/widget", cfg, reviewing.Run(), 7, NEW, HASH) is None
    fake_gh.rule(rf"commits/{OLDER}/statuses", [status()], first=True)
    fake_gh.rule(r"collaborators/octo/permission", stderr="HTTP 403", code=1)
    assert carrying.find("acme/widget", cfg, reviewing.Run(), 7, NEW, HASH) is None


BLOCKED = f"failed: 1 blocking finding in round 1 diff:{HASH}"
OUT_OF_HEADS = f"parked: 4 heads of this pull request were reviewed and none passed (review.max_heads is 4) diff:{HASH}"


@pytest.mark.parametrize("said, labelled, found", [
    (BLOCKED, False, (OLD, "fail")), (OUT_OF_HEADS, True, (OLD, "fail")), (OUT_OF_HEADS, False, None),
    (f"parked: the score stayed under 0.8 after 3 rounds diff:{HASH}", True, None),
    (f"parked: a blocking finding is open on this same change, reviewed on abc diff:{HASH}", True, (OLD, "fail")),
    (f"failed: the diff matches a secret pattern diff:{HASH}", False, None),
    (BLOCKED.replace(HASH, "f" * 16), False, (OLDER, "pass"))])
def test_the_newest_verdict_on_the_same_change_counts_and_a_blocking_one_is_not_asked_again(cfg, fake_gh, said, labelled,
                                                                                         found):
    fake_gh.rule(r"^api graphql", forced(OLDER, OLD))
    fake_gh.rule(rf"commits/{OLD}/statuses", [status("failure", said)])
    fake_gh.rule(rf"commits/{OLDER}/statuses", [status()])
    fake_gh.rule(r"collaborators/octo/permission", {"permission": "admin"})
    assert carrying.find("acme/widget", cfg, reviewing.Run(), 7, NEW, HASH, labelled) == found


def test_a_failure_set_by_an_account_stage_would_not_trust_stops_no_review(cfg, fake_gh):
    fake_gh.rule(r"^api graphql", forced(OLD))
    fake_gh.rule(rf"commits/{OLD}/statuses", [status("failure", BLOCKED)])
    fake_gh.rule(r"collaborators/octo/permission", {"permission": "write"})
    assert carrying.find("acme/widget", cfg, reviewing.Run(), 7, NEW, HASH) is None


def test_the_commits_below_this_head_are_looked_at_first(cfg, fake_gh):
    fake_gh.rule(r"^api graphql", forced(OLD))
    fake_gh.rule(rf"commits/{OLD}/statuses", [status("failure", BLOCKED)])
    fake_gh.rule(rf"commits/{OLDER}/statuses", [status()])
    fake_gh.rule(r"collaborators/octo/permission", {"permission": "admin"})
    assert carrying.find("acme/widget", cfg, reviewing.Run(), 7, NEW, HASH, near=[OLDER]) == (OLDER, "pass")


@pytest.mark.parametrize("passed_at, failed_at, found", [
    ("2026-12-01T10:00:00Z", "2026-12-02T10:00:00Z", (OLD, "fail")),
    ("2026-12-03T10:00:00Z", "2026-12-02T10:00:00Z", (OLDER, "pass"))])
def test_a_newer_failure_on_the_same_change_wins_over_an_older_pass_below_this_head(cfg, fake_gh, passed_at, failed_at,
                                                                                    found):
    """OLDER passed, was force-pushed to OLD with the same change, which `--force` failed; NEW was then pushed on OLDER."""
    fake_gh.rule(r"^api graphql", forced(OLDER, OLD))
    fake_gh.rule(rf"commits/{OLD}/statuses", [status("failure", BLOCKED, at=failed_at)])
    fake_gh.rule(rf"commits/{OLDER}/statuses", [status(at=passed_at)])
    fake_gh.rule(r"collaborators/octo/permission", {"permission": "admin"})
    assert carrying.find("acme/widget", cfg, reviewing.Run(), 7, NEW, HASH, near=[OLDER]) == found
