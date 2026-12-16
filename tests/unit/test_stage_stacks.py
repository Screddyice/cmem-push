"""Stacked pull requests: what lands before what, and what a parked one holds up."""
from cmem_push import records, stacks, staging

SLUG = "acme/widget"


def pr(number, base="staging", head=None, fork=False):
    return {"number": number, "base": base, "head": head or f"feat/{number}", "fork": fork}


def numbers(entries):
    return [(entry["facts"]["number"], entry["parent"], entry["loop"]) for entry in entries]


def test_a_pull_request_is_stacked_on_the_open_one_whose_head_branch_is_its_base():
    looked = [pr(1), pr(2, base="feat/1"), pr(3, base="feat/2"), pr(4, base="release")]
    assert [stacks.parent(facts, looked) for facts in looked] == [None, 1, 2, None]


def test_a_fork_with_the_same_branch_name_is_not_a_parent_and_the_lowest_number_wins():
    looked = [pr(1, head="patch", fork=True), pr(5, head="patch"), pr(4, head="patch"), pr(6, base="patch")]
    assert stacks.parent(looked[3], looked) == 4
    assert stacks.parent(pr(7, base="patch"), [pr(1, head="patch", fork=True)]) is None
    assert stacks.parent(pr(8, base="feat/8", head="feat/8"), [pr(8, base="feat/8", head="feat/8")]) is None


def test_the_order_is_by_number_but_never_a_pull_request_before_the_one_it_is_stacked_on():
    looked = [pr(5), pr(2, base="feat/9"), pr(9, base="feat/12"), pr(12), pr(3)]
    assert numbers(stacks.order(looked)) == [(12, None, False), (9, 12, False), (2, 9, False), (3, None, False),
                                             (5, None, False)]


def test_pull_requests_stacked_in_a_loop_are_marked_and_still_listed_once():
    looked = [pr(1, base="feat/2"), pr(2, base="feat/1"), pr(3, base="feat/1"), pr(4)]
    assert numbers(stacks.order(looked)) == [(1, 2, True), (2, 1, True), (3, 1, True), (4, None, False)]


def test_why_a_pull_request_is_parked_comes_from_its_last_blocked_record(sandbox):
    assert staging.parked_why(SLUG, 7) == ""
    records.add_pr_action(SLUG, 7, "a" * 40, "blocked", note="4 heads reviewed, 2 confirmed findings still open")
    records.add_pr_action(SLUG, 8, "b" * 40, "triaged", verdict="MERGE")
    assert staging.parked_why(SLUG, 7) == "4 heads reviewed, 2 confirmed findings still open"
    records.add_pr_action(SLUG, 9, "c" * 40, "blocked", verdict="parked", note="parked: out of rounds")
    assert staging.parked_why(SLUG, 9) == "out of rounds", "review writes the word parked in front of its note"
    assert staging.parked_why(SLUG, 8) == "", "a row that is not a blocked record says nothing about parking"


def test_the_parked_reason_carries_the_why_when_there_is_one():
    facts = {"draft": False, "labels": ["parked"], "sha": "a" * 40, "base": "staging", "mergeable": "MERGEABLE",
             "checks": {"green": ["t"], "failing": [], "running": [], "waiting": []},
             "review": {"state": "failure", "creator": "boss", "description": "", "ignored": [], "unchecked": []}}
    assert staging.why_not({**facts, "parked": "out of tries"}, "staging")[0] == "is parked: out of tries"
    assert staging.why_not(facts, "staging")[0] == "is parked"
