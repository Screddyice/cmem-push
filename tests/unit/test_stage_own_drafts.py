"""Our own drafts: a later part of a stack `pr --split` opened is marked ready by stage when nothing else
holds it, and every other draft stays one."""
import pytest

from cmem_push import opening, staging
from test_stage_ready import SLUG, answers, facts, pr, run, status

BODY = f"{opening.START}\n## What changes\n\npart 2\n{opening.END}\n"
PART = {"isDraft": True, "headRefName": "feat/big-part-2", "body": BODY}


def test_a_later_part_of_our_own_split_is_ours():
    assert staging.split_draft(pr(**PART))
    assert staging.split_draft(pr(**{**PART, "headRefName": "feat/big-part-12"}))


@pytest.mark.parametrize("over", [
    {"isCrossRepository": True},                        # a fork's branch, even one named like ours
    {"headRefName": "feat/big-part-1"},                 # part 1 is never a draft unless a person asked for one
    {"headRefName": "feat/big-part-02"},
    {"headRefName": "feat/big"},                        # a draft a person opened on a branch of this repo
    {"body": "my own words"},                           # a branch named like a part, without `pr`'s description
    {"body": None},
    {"isDraft": False},
])
def test_a_draft_this_tool_did_not_leave_a_draft_is_not_ours(over):
    assert not staging.split_draft(pr(**{**PART, **over}))


def test_look_reads_the_checks_and_review_of_our_own_draft(fake_gh):
    answers(fake_gh, [run("unit")], [status(creator="boss")])
    fake_gh.rule(r"collaborators/boss/permission", {"permission": "admin"})
    found = staging.look(SLUG, pr(**PART), staging.Trust(SLUG))
    assert found["draft"] and found["ours"] and found["review"]["state"] == "success"
    assert found["checks"]["green"] == ["unit"]
    assert staging.why_not(found, "staging") == [], "ready in every other respect: stage marks it ready"


def test_a_draft_that_is_not_ours_is_not_asked_about(fake_gh):
    found = staging.look(SLUG, pr(**{**PART, "isCrossRepository": True}), staging.Trust(SLUG))
    assert found["draft"] and not found["ours"] and found["review"] is None and fake_gh.calls() == []
    assert staging.why_not(found, "staging") == ["is a draft"]


def test_our_draft_that_is_otherwise_held_stays_a_draft_and_says_why():
    held = facts(draft=True, ours=True, labels=["hold"])
    assert staging.why_not(held, "staging") == ["has the hold label", staging.STAYS_DRAFT]
    red = facts(draft=True, ours=True, checks={"green": [], "failing": ["e2e"], "running": [], "waiting": []})
    assert staging.why_not(red, "staging") == ["checks failing: e2e", staging.STAYS_DRAFT]


@pytest.mark.parametrize("over, owned", [
    ({}, True),                                                     # a branch of this repo
    ({"isCrossRepository": True}, False),                           # a contributor's fork
    ({"isDraft": True}, False),                                     # a draft a person is still working on
    (PART, True),                                                   # a later part of our own split
    ({**PART, "isCrossRepository": True}, False),
])
def test_owned_is_a_branch_of_this_repo_that_is_not_a_persons_draft(over, owned):
    assert staging.owned(pr(**over)) is owned
