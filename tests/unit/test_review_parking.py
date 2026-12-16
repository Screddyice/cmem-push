"""parking.py: a pull request that is out of tries is parked, not reviewed for ever."""
import pytest

from cmem_push import config, judging, parking, records, reviewing, verdicts

A, B, C, D = ("a" * 40, "b" * 40, "c" * 40, "d" * 40)


@pytest.fixture
def cfg(git_repo):
    (git_repo.path / ".cmem-push.json").write_text('{"review": {"max_heads": 3}}')
    return config.load(git_repo.path)


def reviewed(*shas, pr=7):
    for sha in shas:
        records.add_review("acme/widget", pr, sha, "codex", findings=[])


def result(outcome, reason="1 blocking finding in round 1", sha=D, **more):
    return verdicts.Result(7, "", sha, "T", outcome=outcome, reason=reason, base="staging", diff_hash="0" * 16, **more)


def test_heads_are_the_ones_reviewed_since_the_pr_was_last_parked_with_this_one_last(sandbox):
    assert parking.heads("acme/widget", 7, D) == [D]
    reviewed(A, A, B, D)
    reviewed(C, pr=8)
    assert parking.heads("acme/widget", 7, D) == [A, B, D]
    records.add_pr_action("acme/widget", 7, B, "blocked", verdict="parked", note="parked: 3 heads")
    assert parking.heads("acme/widget", 7, D) == [D], "what was tried before the parking does not count again"
    records.add_pr_action("acme/widget", 7, B, "triaged", note="looked at")
    assert parking.heads("acme/widget", 7, D) == [D], "the parking still bounds it when another action came later"
    reviewed(C)
    assert parking.heads("acme/widget", 7, D) == [C, D], "a head reviewed after the parking counts, even in its second"


def test_a_pr_is_parked_when_it_is_not_settled_or_out_of_heads_and_never_on_a_pass(cfg):
    assert parking.due(cfg, result("pass"), [A, B, C, D]) == ""
    assert parking.due(cfg, result("fail"), [A, D]) == ""
    assert parking.due(cfg, result("fail"), [A, B, D]) == (
        "3 heads of this pull request were reviewed and none passed (review.max_heads is 3)")
    assert parking.due(cfg, result("unsure", "the score stayed under 0.8 after 3 rounds"), [D]) == (
        "the score stayed under 0.8 after 3 rounds")


def test_parking_labels_the_pr_and_writes_a_blocked_record(fake_gh, sandbox):
    fake_gh.rule(r"^label create ", "")
    fake_gh.rule(r"^pr edit ", "")
    parked = result("fail", parked="3 heads of this pull request were reviewed and none passed")
    parking.park("acme/widget", parked)
    create, edit = fake_gh.calls(r"^label create ")[0]["argv"], fake_gh.calls(r"^pr edit ")[0]["argv"]
    assert create[:5] == ["label", "create", "parked", "--repo", "acme/widget"] and "--force" in create
    assert edit == ["pr", "edit", "7", "--repo", "acme/widget", "--add-label", "parked"]
    last = records.last_pr_action("acme/widget", 7)
    assert (last["action"], last["verdict"], last["sha"]) == ("blocked", "parked", D)
    assert last["note"] == "parked: 3 heads of this pull request were reviewed and none passed"
    parking.release("acme/widget", 7)
    assert fake_gh.calls(r"^pr edit ")[-1]["argv"][-2:] == ["--remove-label", "parked"]


def test_the_comment_says_what_is_open_what_was_tried_and_how_to_get_back_in_the_queue(sandbox):
    review = reviewing.Review("codex", "gpt-5.5", "changes_requested", "s", [], 3.0, [])
    items = [judging.Item("blocking", "app.py:7 no tenant filter", reviewer="codex", round=1, id=4, state="confirmed"),
             judging.Item("blocking", "app.py:9 wrong sign", reviewer="codex", round=1, id=5, state="disputed"),
             judging.Item("minor", "typo", reviewer="codex", round=1, id=6)]
    parked = result("fail", parked="3 heads of this pull request were reviewed and none passed (review.max_heads is 3)",
                    heads=[A, B, D], rounds=[judging.Round(1, [judging.Part(review, 0.4, items)])],
                    earlier=[f"head {A[:7]}, round 1, codex: [blocking] old one (open)",
                             f"head {B[:7]}, round 1, codex: [blocking] proven one (open: confirmed by a failing test)",
                             f"head {A[:7]}, round 1, codex: [minor] fixed one (fixed: addressed)"])
    text = verdicts.markdown(parked, reviewing.Run())
    assert text.startswith("## cmem-push review: parked\n")
    section = text.split("### Parked")[1].split("###")[0]
    assert "3 heads of this pull request were reviewed and none passed (review.max_heads is 3)." in section
    assert "remove the label `parked` or push a new commit" in section
    assert "- [blocking] app.py:7 no tenant filter (finding 4, confirmed by a failing test)" in section
    assert f"- head {A[:7]}, round 1, codex: [blocking] old one (open)" in section
    assert f"- head {B[:7]}, round 1, codex: [blocking] proven one (open: confirmed by a failing test)" in section
    assert "wrong sign" not in section and "typo" not in section and "fixed one" not in section
    assert f"- Heads reviewed: {A[:7]}, {B[:7]}, {D[:7]}." in section
    assert "- This head: 1 round (codex), lowest score 0.40. Proofs: 1 confirmed, 1 disputed, 0 not made." in section
    assert verdicts.describe(parked).startswith("parked: 3 heads of this pull request were reviewed and none passed")
    assert verdicts.describe(parked).endswith(" diff:" + "0" * 16) and parked.state == "failure"
