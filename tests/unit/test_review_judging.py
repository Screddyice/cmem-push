"""judging.py: rounds of review and scoring for one head of one pull request."""
import pytest

from cmem_push import config, judging, reviewing
from fakes.model_fakes import APPROVE, CHANGES, fake_jev, fake_jury  # noqa: F401

MINOR = {"verdict": "changes_requested", "summary": "Small things.", "findings": ["[minor] app.py:2 unused import"]}
DIFF = "diff --git a/app.py b/app.py\n--- a/app.py\n+++ b/app.py\n@@ -1 +1,2 @@\n a\n+b\n"


@pytest.fixture
def cfg(git_repo):
    return config.load(git_repo.path)


@pytest.fixture
def scores(monkeypatch):
    """Make the merge score answer from a list, one per round, and keep the evidence each was asked on."""
    seen = []

    def use(*values):
        left = list(values)

        def merge_score(run, evidence, into="staging"):
            seen.append(evidence)
            run.count_jev(0.001)
            return left.pop(0)
        monkeypatch.setattr(reviewing, "merge_score", merge_score)
        return seen
    return use


def subject(**more):
    return judging.Subject(pr_text="Title: Fix retries\n\nbody", diff=DIFF, stat=" app.py | 1 +", checks="ci: success",
                           **more)


def test_a_clean_review_with_a_high_score_passes_in_one_round(cfg, fake_jury, fake_jev):
    fake_jury.set(chain=["codex", "devin"], models={"codex": "gpt-5.5"}, peers={"codex": APPROVE})
    fake_jev.set(answers={"safe_to_merge": {"noul": 0.93}}, cost=0.001)
    run, seen = reviewing.Run(), []
    outcome = judging.judge(run, cfg, ["codex", "devin"], subject(rules="REPO RULES\nno prints\n"), on_round=seen.append)
    assert (outcome.decision, outcome.score, len(outcome.rounds)) == ("pass", 0.93, 1) and seen == outcome.rounds
    part = outcome.rounds[0].parts[0]
    assert (part.review.reviewer, part.review.model, part.score, part.items) == ("codex", "gpt-5.5", 0.93, [])
    sent = fake_jury.calls("ask_peer")[0]
    assert sent["instructions"].startswith(reviewing.INSTRUCTIONS) and "REPO RULES" in sent["content"]
    assert sent["content"].endswith(DIFF) and sent["author"] == "claude" and run.jev_calls == 1
    asked = fake_jev.calls()[0]
    assert "into staging" in asked["questions"]["safe_to_merge"]["instructions"]
    assert "ci: success" in asked["state"]["text"] and "approve" not in asked["state"]["text"]


def test_a_blocking_finding_fails_whatever_the_score(cfg, fake_jury, scores):
    fake_jury.set(chain=["codex"], peers={"codex": CHANGES})
    scores(0.99)
    outcome = judging.judge(reviewing.Run(), cfg, ["codex"], subject())
    assert (outcome.decision, len(outcome.rounds)) == ("fail", 1) and "1 blocking finding" in outcome.reason
    items = outcome.rounds[0].items
    assert [(item.severity, item.reviewer, item.round, item.blocks) for item in items] == [
        ("blocking", "codex", 1, True), ("minor", "codex", 1, False)]
    assert items[0].label() == "[blocking] app.py:7 the delete has no tenant filter"


def test_an_unsure_score_gets_another_round_from_a_different_reviewer_with_what_was_said_so_far(cfg, fake_jury, scores):
    fake_jury.set(chain=["codex", "devin"], peers={"codex": MINOR, "devin": APPROVE})
    seen = scores(0.55, 0.9)
    outcome = judging.judge(reviewing.Run(), cfg, ["codex", "devin"], subject(threads=[
        {"path": "app.py", "line": 1, "resolved": False, "author": "octo", "body": "why b?"}]))
    assert (outcome.decision, outcome.score) == ("pass", 0.9)
    assert [r.reviewers for r in outcome.rounds] == [["codex"], ["devin"]] and "round 2" in outcome.reason
    first, second = (call["content"] for call in fake_jury.calls("ask_peer"))
    assert "why b?" in first and "unused import" not in first
    assert "- round 1, codex: [minor] app.py:2 unused import (open)" in second and "why b?" in second
    assert "round 1, codex: [minor] app.py:2 unused import (open)" in seen[1] and "none" in seen[0].split("earlier")[1]


def test_rounds_stop_at_max_rounds_and_the_outcome_is_unsure(git_repo, fake_jury, scores):
    (git_repo.path / ".cmem-push.json").write_text('{"review": {"max_rounds": 2, "threshold": 0.9}}')
    fake_jury.set(chain=["a", "b", "c"], peers={"a": APPROVE, "b": APPROVE, "c": APPROVE})
    scores(0.85, 0.89, 0.99)
    outcome = judging.judge(reviewing.Run(), config.load(git_repo.path), ["a", "b", "c"], subject())
    assert (outcome.decision, outcome.score, len(outcome.rounds)) == ("unsure", 0.89, 2)
    assert outcome.reason == "the score stayed under 0.9 after 2 rounds"


def test_with_no_other_reviewer_left_the_rounds_end_early(cfg, fake_jury, scores):
    fake_jury.set(chain=["codex", "devin"], peers={"codex": APPROVE, "devin": {"fail": "usage limit reached"}})
    scores(0.5)
    run = reviewing.Run()
    run.skip("devin", "usage limit reached")
    outcome = judging.judge(run, cfg, ["codex", "devin"], subject())
    assert (outcome.decision, len(outcome.rounds)) == ("unsure", 1)
    assert outcome.reason == "the score was 0.50 after round 1 and no other reviewer is left to ask"


def test_a_reviewer_that_fails_is_passed_over_and_nobody_answering_is_blocked(cfg, fake_jury, scores):
    fake_jury.set(chain=["codex", "devin"], peers={"codex": {"none": True}, "devin": APPROVE})
    scores(0.95)
    outcome = judging.judge(reviewing.Run(), cfg, ["codex", "devin"], subject())
    assert outcome.decision == "pass" and outcome.rounds[0].reviewers == ["devin"]
    assert [t["outcome"] for t in outcome.rounds[0].parts[0].review.tried] == ["failed", "answered"]
    fake_jury.set(chain=["codex"], peers={"codex": {"none": True}})
    with pytest.raises(reviewing.ReviewBlocked, match="no reviewer answered"):
        judging.judge(reviewing.Run(), cfg, ["codex"], subject())


def test_no_score_is_blocked_never_a_pass(cfg, fake_jury, scores):
    fake_jury.set(chain=["codex"], peers={"codex": APPROVE})
    scores(None)
    seen = []
    with pytest.raises(reviewing.ReviewBlocked, match="without a number") as stop:
        judging.judge(reviewing.Run(), cfg, ["codex"], subject(), on_round=seen.append)
    assert stop.value.exit_code == 3 and seen == []


def test_an_unlabelled_finding_is_minor_and_flagged_and_the_scorer_sees_it_apart(cfg, fake_jury, scores):
    fake_jury.set(chain=["codex"], peers={"codex": {"verdict": "changes_requested", "summary": "s",
                                                    "findings": ["the loop never ends"]}})
    seen = scores(0.9)
    outcome = judging.judge(reviewing.Run(), cfg, ["codex"], subject())
    item = outcome.rounds[0].items[0]
    assert outcome.decision == "pass" and (item.severity, item.flagged) == ("minor", True)
    assert item.label() == "[minor, no label given] the loop never ends"
    assert item.to_dict() == {"severity": "minor", "text": "the loop never ends", "flagged": True, "reviewer": "codex",
                              "round": 1, "piece": 0, "state": "", "why": "", "test": "", "id": None}
    assert "gave no severity (1)" in seen[0]


def test_a_blocking_finding_is_put_to_the_proof_before_it_blocks(cfg, fake_jury, scores):
    fake_jury.set(chain=["codex", "devin"], peers={"codex": CHANGES, "devin": CHANGES})
    seen, proved = scores(0.9, 0.5, 0.9), []

    def dispute(item):
        proved.append(item.text)
        item.state, item.why = "disputed", "the test devin wrote for it passes on this head"
    outcome = judging.judge(reviewing.Run(), cfg, ["codex", "devin"], subject(), prove=dispute)
    blocking, minor = outcome.rounds[0].items
    assert outcome.decision == "pass" and proved == ["app.py:7 the delete has no tenant filter"]
    assert (blocking.state, blocking.blocks, minor.state) == ("disputed", False, "")
    assert "Blocking findings this round (0)" in seen[0]
    assert ("checked and disproven this round, so it is not open: [blocking] app.py:7 the delete has no tenant filter. "
            "Evidence: the test devin wrote for it passes on this head") in seen[0]
    assert "One hole." not in seen[0], "the summary was written before the check"
    assert "Its summary: left out, because it was written before a finding of this review was disproven" in seen[0]

    def confirm(item):
        item.state, item.why, item.test = "confirmed", "a test written by devin fails on this head", "/proofs/t.py"
    outcome = judging.judge(reviewing.Run(), cfg, ["codex", "devin"], subject(), prove=confirm)
    assert (outcome.decision, len(outcome.rounds)) == ("fail", 1) and "Its summary: One hole." in seen[1]
    assert outcome.reason == "1 blocking finding in round 1, 1 confirmed by a failing test"


def test_a_disputed_finding_and_a_low_score_get_another_round_and_the_next_reviewer_is_told(cfg, fake_jury, scores):
    fake_jury.set(chain=["codex", "devin"], peers={"codex": CHANGES, "devin": APPROVE})
    seen = scores(0.5, 0.9)

    def dispute(item):
        item.state, item.why = "disputed", "no test was written"
    outcome = judging.judge(reviewing.Run(), cfg, ["codex", "devin"], subject(), prove=dispute)
    assert (outcome.decision, len(outcome.rounds)) == ("pass", 2)
    line = "round 1, codex: [blocking] app.py:7 the delete has no tenant filter (disproven: no test was written)"
    assert f"- {line}" in fake_jury.calls("ask_peer")[1]["content"] and line in seen[1]
    assert "raise it again only for a reason its evidence does not answer" in fake_jury.calls("ask_peer")[1]["content"]
    assert "Its summary: Nothing wrong found." in seen[1], "nothing in round 2 was disproven"
