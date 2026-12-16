from cmem_push import benchreview

IDS = iter(range(1, 10_000))


def review(pr=1, sha="s1", round=1, reviewer="devin", blocking=0, score=0.9, error="", seconds=30.0, findings=(),
           run_id=None, cost=0.0):
    return {"id": next(IDS), "pr": pr, "sha": sha, "round": round, "reviewer": reviewer, "blocking": blocking,
            "minor": 0, "score": None if error else score, "error": error, "seconds": seconds, "run_id": run_id,
            "cost": cost, "findings": [{"severity": "blocking", "outcome": outcome} for outcome in findings]}


def run(run_id=1, outcome="ok", **detail):
    return {"id": run_id, "command": "review", "outcome": outcome, "detail": detail}


def test_rounds_and_heads_are_counted_per_pr():
    rows = [review(1, "s1", 1, blocking=1, score=0.2), review(1, "s2", 1, score=0.6), review(1, "s2", 2, "codex"),
            review(2, "t1", 1), review(3, "u1", 1, score=0.5), review(3, "u1", 2, "codex", score=0.7),
            review(4, "v1", 1, error="timed out after 200s")]
    found = benchreview.prs(rows, threshold=0.8)
    assert found["prs"] == 4 and found["rounds_per_pr"] == {"median": 1.5, "max": 3}
    assert found["heads_to_pass"] == {"passed": 2, "median": 1.5, "max": 2, "not_passed": 2}


def test_a_blocking_finding_fails_a_head_whatever_the_score_and_a_round_counts_its_lowest_score():
    blocked = [review(1, "s1", 1, blocking=1, score=0.95)]
    assert benchreview.prs(blocked, 0.8)["heads_to_pass"]["passed"] == 0
    pieces = [review(1, "s1", 1, score=0.95), review(1, "s1", 1, "codex", score=0.4)]
    assert benchreview.prs(pieces, 0.8)["heads_to_pass"] == {"passed": 0, "median": None, "max": None, "not_passed": 1}
    assert benchreview.prs([], 0.8) == {"prs": 0, "rounds_per_pr": {"median": None, "max": None},
                                        "heads_to_pass": {"passed": 0, "median": None, "max": None, "not_passed": 0}}


def test_a_disputed_blocking_finding_does_not_block_a_head_as_review_decided_it():
    disputed = {"severity": "blocking", "outcome": "dismissed", "note": "disputed: the test written for it passes"}
    later = {"severity": "blocking", "outcome": "dismissed", "note": "a person dismissed it after the review"}
    rows = [review(1, "s1", 1, blocking=1, score=0.6), review(1, "s1", 2, "codex", score=0.9),  # passed in round 2
            review(2, "t1", 1, blocking=1, score=0.9),                                       # passed in round 1
            review(3, "u1", 1, blocking=1, score=0.9),                                       # failed: it blocked then
            review(4, "v1", 1, score=0.6), review(4, "v1", 2, "codex", blocking=1, score=0.9)]  # passed in round 2
    for row, finding in ((rows[0], disputed), (rows[2], disputed), (rows[3], later), (rows[5], disputed)):
        row["findings"] = [finding]
    assert benchreview.prs(rows, 0.8)["heads_to_pass"] == {"passed": 3, "median": 1, "max": 1, "not_passed": 1}
    assert benchreview.later_rounds(rows, 0.8) == {"heads": 2, "rounds": 2, "new_blocking": 0, "changed_decision": 2,
                                                   "seconds": 60.0}
    assert benchreview.round_payoff(rows, 0.8)[2]["new_blocking"] == 0


def test_later_rounds_say_what_they_found_and_whether_they_changed_the_decision():
    rows = [review(1, "s1", 1, score=0.6), review(1, "s1", 2, "codex", score=0.9, seconds=50.0),        # flipped to a pass
            review(2, "t1", 1, score=0.6), review(2, "t1", 2, "codex", blocking=2, score=0.1, seconds=70.0),  # new blocking
            review(3, "u1", 1, score=0.5), review(3, "u1", 2, "codex", score=0.6), review(3, "u1", 3, "grok", score=0.7),
            review(4, "v1", 1, blocking=1, score=0.2), review(5, "w1", 1)]
    assert benchreview.later_rounds(rows, 0.8) == {"heads": 3, "rounds": 4, "new_blocking": 1, "changed_decision": 1,
                                                   "seconds": 180.0}
    assert benchreview.later_rounds([], 0.8) == {"heads": 0, "rounds": 0, "new_blocking": 0, "changed_decision": 0,
                                                 "seconds": 0.0}


def test_each_reviewer_gets_its_answers_timeouts_and_other_errors():
    rows = [review(reviewer="devin", seconds=20.0), review(reviewer="devin", seconds=40.0),
            review(reviewer="devin", error="timed out after 200s"), review(reviewer="devin", error="no answer in 200s"),
            review(reviewer="devin", error="reply was not a valid review"), review(reviewer="codex", seconds=9.0)]
    runs = [run(1, timed_out=["devin", "grok"]), run(2, run={"timed_out": ["grok"]}), run(3)]
    found = benchreview.reviewers(rows, runs)
    assert found["devin"] == {"answered": 2, "timed_out": 2, "errors": 1, "asked": 5, "timeout_rate": 0.4,
                              "median_seconds": 30.0, "enough": False}
    assert found["codex"]["timeout_rate"] == 0.0 and found["codex"]["asked"] == 1
    assert found["grok"] == {"answered": 0, "timed_out": 2, "errors": 0, "asked": 2, "timeout_rate": 1.0,
                             "median_seconds": None, "enough": False}, "a timeout the runs recorded with no review row"


def test_timeouts_by_size_use_linked_reviews_and_fall_back_to_the_runs_outcome():
    rows = [review(run_id=1), review(run_id=1, round=2), review(error="timed out", run_id=2)]
    linked = review()
    runs = [run(1, diff_bytes=4000), run(2, "blocked", diff_bytes=30000, timed_out=["devin", "codex"]),
            run(3, size={"bytes": 30000}, reviews=[linked["id"]], timed_out=["devin"]),
            run(4, "failed", diff_bytes=30000), run(5, "blocked", diff_bytes=90000), run(6, timed_out=["devin"])]
    found = benchreview.by_size(rows + [linked], runs)
    assert found["unknown_size"] == {"runs": 1, "asked": 2, "timed_out": 1}
    assert [(b["up_to"], b["runs"], b["asked"], b["timed_out"]) for b in found["sizes"]] == [
        (5000, 1, 2, 0), (35000, 3, 5, 3), (100000, 1, 0, 0)]
    assert found["sizes"][1]["answered_share"] == 0.4 and found["sizes"][2]["answered_share"] is None


def test_findings_cost_and_reviews_repeated_on_one_head():
    rows = [review(1, "s1", 1, findings=["fixed", "fixed", "dismissed", "open"], cost=0.02, seconds=30.0),
            review(1, "s1", 1, "codex", seconds=45.0), review(1, "s1", 1, "grok", error="timed out"),
            review(2, "t1", 1), review(2, "t1", 2, "codex")]
    assert benchreview.findings(rows) == {"fixed": 2, "dismissed": 1, "open": 1}
    assert benchreview.duplicates(rows) == [{"pr": 1, "sha": "s1", "round": 1, "times": 2, "seconds": 45.0}]
    runs = [run(1, jev_cost=0.004, jev_calls=3), run(2, run={"jev_cost": 0.001, "jev_calls": 1}), run(3)]
    # A row's cost is its round's share of the run's JEV spend, already in the run's jev_cost: it is not
    # added again, and nothing measures what a reviewer CLI costs, so that is reported as not measured.
    assert benchreview.cost(rows, runs) == {"jev_cost": 0.025, "jev_calls": 4, "runs_without_jev_cost": 1,
                                            "jev_cost_from_rows": 0.02,
                                            "reviewer_cost": None, "reviewer_cost_measured": False}


def test_a_rounds_jev_share_is_counted_from_its_row_only_when_no_run_recorded_it():
    """A run that was killed leaves its rows and no cost of its own. Those dollars were spent, so they are
    counted from the rows; a row whose run did record its cost is in that run's figure already."""
    rows = [review(1, "s1", 1, cost=0.003, run_id=1), review(1, "s1", 2, "codex", cost=0.002, run_id=1),
            review(2, "t1", 1, cost=0.004, run_id=2), review(3, "u1", 1, cost=0.006)]
    listed = review(4, "v1", 1, cost=0.001)
    runs = [run(1, jev_cost=0.005, jev_calls=4), run(2), run(5, jev_cost=0.001, jev_calls=1, reviews=[listed["id"]])]
    found = benchreview.cost(rows + [listed], runs)
    assert found["jev_cost"] == 0.016 and found["jev_cost_from_rows"] == 0.01, "0.005 + 0.001 from runs, 0.004 + 0.006 from rows"
    assert found["runs_without_jev_cost"] == 1 and found["reviewer_cost"] is None


def test_flags_name_the_reviewer_that_times_out_and_the_repeated_review():
    slow = [review(reviewer="devin") for _ in range(13)] + [review(reviewer="devin", error="timed out") for _ in range(7)]
    fine = [review(reviewer="codex", pr=at + 10) for at in range(14)] + [
        review(reviewer="codex", pr=at + 40, error="timed out") for at in range(6)]
    few = [review(reviewer="grok", pr=99, error="timed out") for _ in range(5)]
    flags = benchreview.flags(benchreview.reviewers(slow + fine + few, []), benchreview.duplicates(slow))
    assert [flag["text"] for flag in flags] == [
        "drop from the order: devin timed out 7 of 20 times it was asked (35%)",
        "duplicate work: PR #1 at s1 was reviewed 13 times in round 1, 360.0s spent on the repeats"]
    assert flags[0]["numbers"] == {"asked": 20, "timed_out": 7, "timeout_rate": 0.35}


def test_each_later_round_is_counted_on_its_own():
    rows = [review(1, "s1", 1, score=0.6), review(1, "s1", 2, "codex", score=0.9, seconds=50.0),       # round 2 flips it
            review(2, "t1", 1, score=0.6), review(2, "t1", 2, "codex", score=0.7, seconds=40.0),
            review(2, "t1", 3, "grok", blocking=1, score=0.1, seconds=60.0),                             # round 3 blocks
            review(3, "u1", 1, score=0.5), review(3, "u1", 2, "codex", blocking=1, score=0.2, seconds=30.0),
            review(3, "u1", 3, "grok", score=0.9, seconds=20.0),                                         # still blocked
            review(4, "v1", 1), review(5, "w1", 1, error="timed out"), review(5, "w1", 2, "codex", score=0.9)]
    assert benchreview.round_payoff(rows, 0.8) == {
        2: {"heads": 3, "new_blocking": 1, "changed_decision": 1, "changed": 2, "seconds": 120.0},
        3: {"heads": 2, "new_blocking": 1, "changed_decision": 0, "changed": 1, "seconds": 80.0}}
    assert benchreview.round_payoff([], 0.8) == {}
