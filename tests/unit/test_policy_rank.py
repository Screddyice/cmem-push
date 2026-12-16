import pytest

from cmem_push import config, ledger, policy, records

SETTINGS = config.DEFAULTS["policy"]


def answers(reviewer, caught=12, defects=16, alarms=1, clean=8, errors=0, seconds=40.0, prefix="case"):
    """Eval rows for one reviewer: the last `errors` defect cases are errors, the first `caught` are caught."""
    rows = []
    for at in range(defects):
        failed = at >= defects - errors
        rows.append({"case_id": f"{prefix}-d{at}", "reviewer": reviewer, "label": "defect", "category": "logic-edge",
                     "error": "timed out after 200s" if failed else "", "caught": None if failed else at < caught,
                     "named": None if failed else at < caught, "false_alarm": None if failed else False,
                     "score": None if failed else 0.3, "seconds": 200.0 if failed else seconds, "noise": 0})
    for at in range(clean):
        rows.append({"case_id": f"{prefix}-c{at}", "reviewer": reviewer, "label": "clean", "category": "refactor-move",
                     "error": "", "caught": None, "named": None, "false_alarm": at < alarms, "score": 0.9,
                     "seconds": seconds, "noise": 0})
    return rows


def live(reviewer, count=1, error="", seconds=40.0):
    return [{"reviewer": reviewer, "error": error, "seconds": seconds} for _ in range(count)]


def test_utility_is_catch_rate_less_false_alarms_less_seconds_with_smoothed_rates():
    got = policy.measure(SETTINGS, answers("devin"), [])["devin"]
    assert (got["cases"], got["needed"], got["defects"], got["caught"], got["clean"], got["false_alarms"]) == (
        24, 16, 16, 12, 8, 1)
    assert got["catch_rate"] == pytest.approx(13 / 18) and got["false_alarm_rate"] == pytest.approx(2 / 10)
    assert got["median_seconds"] == 40.0 and got["error_rate"] == 0.0 and got["status"] == "ranked"
    assert got["utility"] == pytest.approx(13 / 18 - 1.0 * 0.2 - 0.1 * 40 / 200)


def test_the_weights_come_from_the_policy_settings():
    settings = {**SETTINGS, "false_alarm_weight": 2.0, "seconds_weight": 0.5}
    got = policy.measure(settings, answers("devin"), [])["devin"]
    assert got["utility"] == pytest.approx(13 / 18 - 2.0 * 0.2 - 0.5 * 40 / 200)


def test_an_error_is_a_miss_so_failing_on_the_hard_cases_cannot_look_good():
    got = policy.measure(SETTINGS, answers("devin", caught=12, errors=4), [])["devin"]
    assert got["caught"] == 12 and got["catch_rate"] == pytest.approx(13 / 18), "over all 16 defects, not the 12 answered"
    assert got["errors"] == 4 and got["error_rate"] == pytest.approx(4 / 24) and got["status"] == "ranked"


def test_live_reviews_count_towards_seconds_and_the_error_rate():
    rows = answers("devin", errors=4)
    got = policy.measure(SETTINGS, rows, live("devin", 20, seconds=100.0) + live("devin", 6, error="timed out"))["devin"]
    assert got["live_reviews"] == 26 and got["asked"] == 50 and got["error_rate"] == pytest.approx(10 / 50)
    assert got["median_seconds"] == 70.0, "20 eval answers at 40s and 20 live reviews at 100s"
    over = policy.measure(SETTINGS, rows, live("devin", 12, error="no answer in 200s"))["devin"]
    assert over["error_rate"] == pytest.approx(16 / 36) and over["status"] == "error rate over the limit"
    assert over["utility"] is not None, "the number is still shown; it is just not ranked"


def test_too_few_cases_is_not_enough_data_with_the_count_it_has_and_needs():
    got = policy.measure(SETTINGS, answers("devin", defects=10, caught=10, clean=5), [], ["devin", "grok"])
    assert (got["devin"]["status"], got["devin"]["cases"], got["devin"]["needed"]) == ("not enough data", 15, 16)
    assert got["devin"]["utility"] is None
    assert got["grok"] == {**got["grok"], "status": "not enough data", "cases": 0, "utility": None,
                           "catch_rate": None, "false_alarm_rate": None, "median_seconds": None, "error_rate": None}
    assert list(policy.measure(SETTINGS, answers("devin") + answers("codex"), [], ["codex"])) == ["codex"]
    assert list(policy.measure(SETTINGS, answers("devin") + answers("codex"), live("grok"))) == ["codex", "devin", "grok"]


def test_a_rate_with_no_case_under_it_is_not_measured_so_the_reviewer_is_not_ranked():
    no_defect = policy.measure(SETTINGS, answers("devin", defects=0, caught=0, clean=16, alarms=0), [])["devin"]
    assert (no_defect["cases"], no_defect["defects"], no_defect["status"]) == (16, 0, "not enough data")
    assert no_defect["catch_rate"] is None and no_defect["utility"] is None
    assert no_defect["false_alarm_rate"] == pytest.approx(1 / 18) and no_defect["why"] == "no defect case"
    no_clean = policy.measure(SETTINGS, answers("devin", defects=16, caught=16, clean=0), [])["devin"]
    assert no_clean["false_alarm_rate"] is None and no_clean["utility"] is None
    assert (no_clean["status"], no_clean["why"]) == ("not enough data", "no clean case answered")
    too_few = policy.measure(SETTINGS, answers("devin", defects=10, caught=10, clean=5), [])["devin"]
    assert too_few["why"] == "15 of 16 cases"


def test_the_report_says_which_kind_of_case_is_missing_not_a_count_that_looks_like_enough():
    from cmem_push.commands import policy as report
    no_defect = policy.measure(SETTINGS, answers("devin", defects=0, caught=0, clean=16, alarms=0), [])["devin"]
    line = report._reviewer("devin", no_defect)
    assert "not enough data: no defect case" in line and "16 of 16" not in line
    too_few = policy.measure(SETTINGS, answers("devin", defects=10, caught=10, clean=5), [])["devin"]
    assert "not enough data: 15 of 16 cases" in report._reviewer("devin", too_few)


@pytest.fixture
def seeded(sandbox):
    """An eval run in the ledger: devin is good, codex is slower and noisier, cursor fails too often."""
    run = records.start_eval_run("review", 24, ["devin", "codex", "cursor", "grok"])
    rows = (answers("devin", caught=14) + answers("codex", caught=10, alarms=3, seconds=90.0)
            + answers("cursor", caught=8, errors=8) + answers("grok", defects=4, caught=4, clean=2))
    for row in rows:
        records.add_eval_result(run, row.pop("case_id"), row.pop("label"), row.pop("reviewer"), **row)
    return run


def test_rank_orders_by_utility_then_too_little_data_then_too_many_errors(seeded):
    cfg = config.DEFAULTS
    got = policy.rank(cfg, ledger, ["cursor", "grok", "codex", "devin", "newcomer"], {"paths": ["app/x.py"]})
    assert got.order == ["devin", "codex", "grok", "newcomer", "cursor"]
    assert {name: entry["status"] for name, entry in got.detail.items()} == {
        "devin": "ranked", "codex": "ranked", "grok": "not enough data", "newcomer": "not enough data",
        "cursor": "error rate over the limit"}
    assert got.detail["devin"]["utility"] > got.detail["codex"]["utility"]
    assert "2 of 5 reviewers ranked" in got.basis and "16 cases" in got.basis
    assert policy.rank(cfg, None, ["codex", "devin"], None).order == ["devin", "codex"]
    assert policy.rank(cfg, ledger.path(), ["codex", "devin"], None).order == ["devin", "codex"]


def test_rank_is_none_when_fewer_than_two_reviewers_can_be_ranked(seeded, sandbox):
    cfg = config.DEFAULTS
    assert policy.rank(cfg, ledger, ["devin", "grok", "cursor"], None) is None
    assert policy.rank(cfg, ledger, ["devin"], None) is None and policy.rank(cfg, ledger, [], None) is None
    strict = {**cfg, "policy": {**cfg["policy"], "min_cases": 25}}
    assert policy.rank(strict, ledger, ["devin", "codex"], None) is None
    assert policy.rank(cfg, sandbox / "empty.db", ["devin", "codex"], None) is None


def test_the_newest_answer_for_a_case_is_the_one_that_counts(seeded):
    again = records.start_eval_run("review", 24, ["codex"])
    for row in answers("codex", caught=16, alarms=0, seconds=10.0):
        records.add_eval_result(again, row.pop("case_id"), row.pop("label"), row.pop("reviewer"), **row)
    got = policy.rank(config.DEFAULTS, ledger, ["devin", "codex"], None)
    assert got.order == ["codex", "devin"] and got.detail["codex"]["cases"] == 24 and got.detail["codex"]["caught"] == 16


def test_live_reviews_in_the_ledger_can_take_a_reviewer_out_of_the_ranking(seeded):
    for _ in range(20):
        records.add_review("acme/widget", 1, "s1", "codex", error="timed out after 200s")
    got = policy.rank(config.DEFAULTS, ledger, ["devin", "codex", "grok"], None)
    assert got is None, "codex is over the error limit now, and one ranked reviewer is no ranking"
    found = policy.measured(config.DEFAULTS, ledger, ["codex"])["codex"]
    assert found["status"] == "error rate over the limit" and found["live_reviews"] == 20
