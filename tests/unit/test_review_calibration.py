"""review.calibration: the pass mark compares a measured probability, and every reader uses the same number."""
import json

import pytest

from cmem_push import benchreview, calibration, config, judging, policymarks, pullreview, remembered, reviewing, verdicts
from fakes.model_fakes import APPROVE, CHANGES, fake_jev, fake_jury  # noqa: F401

POINTS = [[0.1, 0.4], [0.4, 0.85], [0.9, 0.97]]
DIFF = "diff --git a/app.py b/app.py\n--- a/app.py\n+++ b/app.py\n@@ -1 +1,2 @@\n a\n+b\n"


def load(git_repo, **review):
    (git_repo.path / ".cmem-push.json").write_text(json.dumps({"review": review}))
    return config.load(git_repo.path)


def subject():
    return judging.Subject(pr_text="Title: Fix retries\n\nbody", diff=DIFF, stat=" app.py | 1 +", checks="ci: success")


@pytest.fixture
def scores(monkeypatch):
    """The merge score answers from a list, one per round; the list of evidence it was asked on comes back."""
    def use(*values):
        left, seen = list(values), []

        def merge_score(run, evidence, into="staging"):
            seen.append(evidence)
            return left.pop(0)
        monkeypatch.setattr(reviewing, "merge_score", merge_score)
        return seen
    return use


def test_without_a_calibration_the_compared_number_is_the_raw_score_itself(git_repo):
    review = config.load(git_repo.path).review
    assert review.calibration == []
    raws = [0.0, 0.02, 0.1, 0.4, 0.43, 0.79999, 0.8, 0.83, 0.99, 1.0]
    assert [calibration.compared(review, raw) for raw in raws] == raws
    assert [calibration.passes(review, raw) for raw in raws] == [raw >= 0.8 for raw in raws]
    assert calibration.compared(review, None) is None and calibration.passes(review, None) is False
    assert calibration.told(review, 0.834) == "0.83" and calibration.extra(review, 0.83) == {}


def test_the_default_path_keeps_every_word_and_number_it_had(git_repo, fake_jury, scores):
    """Fails if the path with review.calibration unset changes what is said or stored."""
    cfg = config.load(git_repo.path)
    fake_jury.set(chain=["codex", "devin"], peers={"codex": APPROVE, "devin": APPROVE})
    scores(0.5, 0.93)
    outcome = judging.judge(reviewing.Run(), cfg, ["codex", "devin"], subject())
    assert outcome.reason == "no blocking finding and a merge score of 0.93 in round 2"
    result = verdicts.Result(7, "", "a" * 40, "Fix retries", outcome.decision, outcome.reason, outcome.rounds,
                             threshold=0.8, base="staging", diff_hash="0" * 16)
    assert "probability" not in result.to_dict() and "compared" not in result.to_dict()
    assert "Merge score 0.93 (passes at 0.80), 2 rounds." in verdicts.markdown(result, reviewing.Run())
    assert verdicts.describe(result) == "passed: no blocking finding and a merge score of 0.93 in round 2 diff:" + "0" * 16
    scores(0.5, 0.5, 0.5)
    fake_jury.set(chain=["a", "b", "c"], peers={"a": APPROVE, "b": APPROVE, "c": APPROVE})
    assert judging.judge(reviewing.Run(), cfg, ["a", "b", "c"], subject()).reason == \
        "the score stayed under 0.8 after 3 rounds"


@pytest.mark.parametrize("value", [
    "0.5", [0.5], [[0.5]], [[0.5, 0.6, 0.7]], [["0.1", 0.5]], [[True, 0.5]], [[0.1, 1.2]], [[-0.1, 0.5]],
    [[0.2, 0.5], [0.2, 0.6]], [[0.3, 0.5], [0.2, 0.6]], [[0.1, 0.6], [0.2, 0.5]], [[0.1, float("nan")]]])
def test_a_calibration_is_pairs_of_numbers_with_raw_scores_rising_and_probabilities_not_falling(git_repo, value):
    (git_repo.path / ".cmem-push.json").write_text(json.dumps({"review": {"calibration": value}}))
    with pytest.raises(config.ConfigError, match="review.calibration"):
        config.load(git_repo.path)


def test_a_raw_score_becomes_the_probability_of_the_highest_point_at_or_under_it(git_repo):
    review = load(git_repo, calibration=POINTS + [[0.95, 0.97]]).review
    assert [calibration.compared(review, raw) for raw in (0.0, 0.09, 0.1, 0.39, 0.4, 0.43, 0.9, 0.96, 1)] == [
        0.0, 0.0, 0.4, 0.4, 0.85, 0.85, 0.97, 0.97, 0.97]
    assert calibration.told(review, 0.43) == "probability 0.85 (raw score 0.43)"
    assert calibration.extra(review, 0.43) == {"probability": 0.85, "compared": "probability"}


def test_review_passes_on_the_probability_and_says_both_numbers(git_repo, fake_jury, scores):
    cfg = load(git_repo, calibration=POINTS)
    fake_jury.set(chain=["codex", "devin"], peers={"codex": APPROVE, "devin": APPROVE})
    seen = scores(0.43)
    outcome = judging.judge(reviewing.Run(), cfg, ["codex", "devin"], subject())
    assert (outcome.decision, outcome.score, len(outcome.rounds), len(seen)) == ("pass", 0.43, 1, 1)
    assert outcome.reason == "no blocking finding and a merge probability of 0.85 (raw score 0.43) in round 1"
    result = verdicts.Result(7, "", "a" * 40, "Fix retries", outcome.decision, outcome.reason, outcome.rounds,
                             threshold=0.8, base="staging", diff_hash="0" * 16, calibration=cfg.review.calibration)
    body = verdicts.markdown(result, reviewing.Run())
    assert "Merge score 0.43 raw, probability 0.85 by review.calibration: the probability is what is compared " \
           "with the pass mark 0.80, 1 round." in body
    assert "| 0.43 (p 0.85) |" in body
    assert "merge probability of 0.85 (raw score 0.43) in round 1 diff:" in verdicts.describe(result)
    assert (result.to_dict()["probability"], result.to_dict()["compared"]) == (0.85, "probability")


def test_a_high_raw_score_with_a_low_probability_gets_another_round_and_the_score_is_asked_once_a_round(
        git_repo, fake_jury, scores):
    cfg = load(git_repo, calibration=[[0.0, 0.1], [0.95, 0.9]], max_rounds=2)
    fake_jury.set(chain=["codex", "devin"], peers={"codex": APPROVE, "devin": APPROVE})
    seen = scores(0.93, 0.93)
    outcome = judging.judge(reviewing.Run(), cfg, ["codex", "devin"], subject())
    assert (outcome.decision, len(outcome.rounds), len(seen)) == ("unsure", 2, 2)
    assert outcome.reason == ("the merge probability stayed under 0.8 after 2 rounds "
                              "(last: probability 0.10 (raw score 0.93))")


def test_a_proven_blocking_finding_fails_whatever_the_probability(git_repo, fake_jury, scores):
    cfg = load(git_repo, calibration=[[0.0, 0.99]])
    fake_jury.set(chain=["codex"], peers={"codex": CHANGES})
    scores(0.99)

    def prove(item):
        item.state, item.why = judging.CONFIRMED, "a test fails"
    outcome = judging.judge(reviewing.Run(), cfg, ["codex"], subject(), prove=prove)
    assert outcome.decision == "fail" and "confirmed by a failing test" in outcome.reason


def test_a_remembered_pass_stands_on_the_number_review_compared(git_repo):
    mine = {"outcome": "pass", "score": 0.43, "parked": "", "posted": True}
    assert pullreview._stands(mine, load(git_repo, calibration=POINTS)) is True
    assert pullreview._stands(mine, load(git_repo)) is False
    assert pullreview._stands({**mine, "score": 0.83}, load(git_repo, calibration=[[0.0, 0.1], [0.9, 0.9]])) is False


def test_a_piece_that_passed_before_is_kept_by_the_same_number(git_repo):
    cfg = load(git_repo, calibration=POINTS)
    cut = judging._Cut(cfg, judging.Subject(pr_text="", diff=DIFF))
    cut.pieces = [{"prefix": "", "diff": DIFF}, {"prefix": "", "diff": DIFF.replace("app.py", "lib.py")}]
    first, second = (judging.digest(piece) for piece in cut.pieces)
    assert cut.kept({first: 0.43, second: 0.0}, cfg.review) == {1: 0.43}
    assert cut.kept({first: 0.43, second: 0.0}, load(git_repo).review) == {}


def test_bench_and_policy_count_a_pass_on_the_same_number(git_repo):
    rows = [{"id": 1, "pr": 1, "sha": "s1", "round": 1, "reviewer": "devin", "blocking": 0, "minor": 0,
             "score": 0.43, "error": "", "seconds": 1.0, "run_id": None, "cost": 0.0, "findings": []}]
    assert benchreview.prs(rows, 0.8, POINTS)["heads_to_pass"]["passed"] == 1
    assert benchreview.prs(rows, 0.8)["heads_to_pass"]["passed"] == 0
    clean = [{"label": "clean", "error": "", "score": 0.43, "caught": None, "false_alarm": False}] * 16
    defects = [{"label": "defect", "error": "", "score": 0.05, "caught": True, "false_alarm": False}] * 16
    settings = config.DEFAULTS["policy"]
    assert policymarks.thresholds(settings, clean + defects, 0.8, POINTS)["configured"]["clean_blocked"] == 0
    assert policymarks.thresholds(settings, clean + defects, 0.8)["configured"]["clean_blocked"] == 16


def test_the_ledger_keeps_the_raw_score_and_the_probability_beside_it(git_repo):
    class Args:
        slug, detail = "acme/widget", {}
    again = {"score": 0.43, "blocking": False, "records": {}, "posted": False, "sha": "a" * 40}
    entry = remembered.keep(Args, verdicts.Result(7, "", "a" * 40, "Fix", "pass", "ok", again=again, calibration=POINTS))
    assert (entry["score"], entry["probability"], entry["compared"]) == (0.43, 0.85, "probability")
    plain = remembered.keep(Args, verdicts.Result(7, "", "a" * 40, "Fix", "pass", "ok", again=again))
    assert "probability" not in plain and "compared" not in plain
