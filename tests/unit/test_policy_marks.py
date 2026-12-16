import pytest

from cmem_push import calibration, config, policymarks

SETTINGS = config.DEFAULTS["policy"]


def defect(score, caught=False, alarm=False, error="", blocking=True):
    return {"label": "defect", "error": error, "score": None if error else score, "caught": None if error else caught,
            "false_alarm": None if error or not blocking else alarm}


def clean(score, alarm=False, error=""):
    return {"label": "clean", "error": error, "score": None if error else score, "caught": None,
            "false_alarm": None if error else alarm}


def rows(missed=(), clean_scores=(), caught=16, more=()):
    """16 blocking defects caught with a low score unless told otherwise, the missed ones with their scores."""
    return ([defect(0.1, caught=True) for _ in range(caught)] + [defect(score) for score in missed]
            + [clean(score) for score in clean_scores] + list(more))


def test_an_unsafe_pass_is_a_blocking_defect_at_or_over_the_cut_with_no_blocking_finding():
    data = rows(missed=[0.55, 0.72, 0.9, 0.9], clean_scores=[0.95] * 12 + [0.58] * 2 + [0.77] * 2)
    table = policymarks.thresholds(SETTINGS, data, configured=0.8)
    assert [cut["cut"] for cut in table["cuts"]] == [round(0.05 * step, 2) for step in range(1, 20)]
    assert table["cuts"][9] == {"cut": 0.5, "unsafe": 4, "unsafe_share": 0.2, "clean_blocked": 0,
                                "clean_blocked_share": 0.0, "meets": False}
    assert table["cuts"][1]["unsafe"] == 4 and table["cuts"][1]["clean_blocked"] == 0, "the scan starts at 0.05"
    assert [(cut["unsafe"], cut["clean_blocked"]) for cut in table["cuts"][9:]] == [
        (4, 0), (4, 0), (3, 2), (3, 2), (3, 2), (2, 2), (2, 4), (2, 4), (2, 4), (0, 4)]
    assert (table["defects"], table["clean"], table["enough"]) == (20, 16, True)
    assert table["recommended"] == 0.75 and table["configured"] == {**table["cuts"][15], "cut": 0.8}


def test_a_blocking_finding_keeps_a_defect_from_merging_whatever_its_score():
    data = rows(missed=[], clean_scores=[0.95] * 16, caught=14, more=[defect(0.99, alarm=True), defect(0.99, caught=True)])
    table = policymarks.thresholds(SETTINGS, data, 0.8)
    assert all(cut["unsafe"] == 0 for cut in table["cuts"]) and table["recommended"] == 0.05


def test_a_blocking_finding_on_a_clean_case_blocks_it_at_every_cut():
    data = rows(clean_scores=[0.99] * 14, more=[clean(0.99, alarm=True), clean(0.99, alarm=True)])
    table = policymarks.thresholds(SETTINGS, data, 0.8)
    assert {cut["clean_blocked"] for cut in table["cuts"]} == {2}


def test_minor_defects_errors_and_unscored_answers_are_left_out_of_the_table():
    data = rows(clean_scores=[0.9] * 16, more=[defect(0.99, blocking=False), defect(0, error="timed out"),
                                               clean(0, error="timed out"), {**defect(0.5), "score": None}])
    table = policymarks.thresholds(SETTINGS, data, 0.8)
    assert (table["defects"], table["clean"]) == (16, 16) and table["cuts"][0]["unsafe"] == 0


def test_no_cut_that_meets_both_limits_recommends_none_and_says_so():
    data = rows(missed=[0.99] * 4, clean_scores=[0.2] * 16)
    table = policymarks.thresholds(SETTINGS, data, 0.8)
    assert table["recommended"] is None and table["enough"] is True and not any(cut["meets"] for cut in table["cuts"])
    lenient = policymarks.thresholds({**SETTINGS, "max_unsafe_pass": 0.2, "max_clean_blocked": 1.0}, data, 0.8)
    assert lenient["recommended"] == 0.05


def test_too_few_answers_is_not_enough_data_with_both_counts():
    table = policymarks.thresholds(SETTINGS, rows(clean_scores=[0.9] * 8, caught=14), 0.8)
    assert table["enough"] is False and table["recommended"] is None
    assert (table["defects"], table["clean"], table["needed"]) == (14, 8, 16)
    assert policymarks.thresholds(SETTINGS, [], 0.8)["cuts"] == []


def test_a_configured_mark_between_the_cuts_is_judged_on_the_same_data():
    data = rows(missed=[0.82, 0.9, 0.9, 0.9], clean_scores=[0.95] * 15 + [0.81])
    assert policymarks.thresholds(SETTINGS, data, 0.83)["configured"] == {
        "cut": 0.83, "unsafe": 3, "unsafe_share": 0.15, "clean_blocked": 1, "clean_blocked_share": 1 / 16, "meets": False}


def band(up_to, asked, timed_out):
    return {"up_to": up_to, "runs": asked, "asked": asked, "timed_out": timed_out,
            "answered_share": (asked - timed_out) / asked if asked else None}


def test_the_size_limit_is_the_largest_size_where_nine_asks_in_ten_were_answered():
    sizes = [band(5000, 10, 0), band(10000, 3, 3), band(20000, 10, 1), band(35000, 10, 2), band(50000, 20, 0)]
    found = policymarks.size_limit(SETTINGS, sizes)
    assert found["recommended"] == 20000 and found["enough"] is True and found["asked"] == 50
    assert found["stopped_at"] == {"up_to": 35000, "asked": 10, "answered": 8, "share": 0.8}
    assert found["too_few"] == [10000], "three asks say nothing about a size, so that band is not judged"


def test_the_size_limit_with_nothing_over_the_line_or_too_little_data():
    assert policymarks.size_limit(SETTINGS, [band(5000, 10, 2), band(10000, 10, 0)])["recommended"] is None
    clear = policymarks.size_limit(SETTINGS, [band(5000, 10, 0), band(None, 10, 0)])
    assert clear["recommended"] is None and clear["stopped_at"] is None and clear["no_limit_seen"] is True
    few = policymarks.size_limit(SETTINGS, [band(5000, 6, 0), band(10000, 4, 4)])
    assert few == {**few, "enough": False, "recommended": None, "asked": 6, "needed": 16}
    assert policymarks.size_limit(SETTINGS, [])["enough"] is False


def test_a_later_round_pays_when_it_changed_a_result_and_never_pays_after_enough_heads_without_one():
    payoff = {2: {"heads": 20, "new_blocking": 2, "changed_decision": 3, "changed": 5, "seconds": 900.0},
              3: {"heads": 16, "new_blocking": 0, "changed_decision": 0, "changed": 0, "seconds": 640.0},
              4: {"heads": 3, "new_blocking": 1, "changed_decision": 0, "changed": 1, "seconds": 90.0}}
    found = policymarks.rounds(SETTINGS, payoff)
    assert found[2] == {**payoff[2], "enough": True, "needed": 16, "verdict": "pays", "seconds_per_change": 180.0}
    assert found[3] == {**payoff[3], "enough": True, "needed": 16, "verdict": "never pays", "seconds_per_change": None}
    assert found[4]["verdict"] == "not enough data" and found[4]["enough"] is False
    assert policymarks.rounds(SETTINGS, {}) == {}


def resolution(solver, verified, kind="merge"):
    return {"solver": solver, "verified": verified, "kind": kind, "seconds": 60.0}


def test_the_solver_whose_resolutions_verify_most_often_is_named_with_the_counts():
    rows = ([resolution("swe-2", True)] * 12 + [resolution("swe-2", False)] * 4 + [resolution("gpt-x", True)] * 10
            + [resolution("gpt-x", False)] * 10 + [resolution("opus", True)] * 3 + [resolution("", False)] * 2)
    found = policymarks.solvers(SETTINGS, rows)
    assert found["solvers"] == {
        "gpt-x": {"attempts": 20, "verified": 10, "rate": 0.5, "enough": True},
        "opus": {"attempts": 3, "verified": 3, "rate": 1.0, "enough": False},
        "swe-2": {"attempts": 16, "verified": 12, "rate": 0.75, "enough": True}}
    assert found["best"] == "swe-2" and found["needed"] == 16 and found["no_solver"] == 2, "three attempts prove nothing"
    none = policymarks.solvers(SETTINGS, [resolution("opus", True)] * 3)
    assert none["best"] is None and policymarks.solvers(SETTINGS, [])["solvers"] == {}


def scored(label, score, minor=False, error=""):
    """An eval answer as the calibration reads it. A minor defect has no false_alarm, as eval stores it."""
    return {"label": label, "error": error, "score": None if error else score, "caught": None,
            "false_alarm": None if label == "clean" or minor or error else False}


FEW = {**SETTINGS, "min_cases": 4}  # the small samples below hold at least four of each kind


def test_the_calibration_table_counts_the_safe_cases_at_or_over_each_raw_cut_and_smooths_the_share():
    data = ([scored("defect", 0.02)] * 6 + [scored("defect", 0.12)] * 2 + [scored("defect", 0.3, minor=True)] * 2
            + [scored("clean", 0.3)] * 4 + [scored("clean", 0.6)] * 4 + [scored("clean", 0.0, error="timed out")])
    found = policymarks.calibration(FEW, data)
    assert (found["cases"], found["safe"], found["unsafe"]) == (18, 10, 8), "the error is not a scored case"
    assert (found["needed"], found["enough"]) == (4, True)
    assert [row["cut"] for row in found["rows"]] == [round(0.05 * step, 2) for step in range(1, 20)]
    first, = (row for row in found["rows"] if row["cut"] == 0.05)
    assert first == {"cut": 0.05, "cases": 12, "safe": 10, "share": 11 / 14}
    at_15, = (row for row in found["rows"] if row["cut"] == 0.15)
    assert (at_15["cases"], at_15["safe"], at_15["share"]) == (10, 10, 11 / 12), "a minor defect is safe"
    top, = (row for row in found["rows"] if row["cut"] == 0.65)
    assert top == {"cut": 0.65, "cases": 0, "safe": 0, "share": None}, "no probability for a row with no case"
    assert found["recommended"] == [[0.05, 0.78], [0.15, 0.91]], "5/6 above 0.15 is every case safe: it caps nothing"
    assert config_ok(found["recommended"])


def test_cases_that_were_all_safe_never_lower_a_point_however_few_they_are():
    """The smoothed share of two safe cases is 3/4, lower than 23/24 for all twenty-two. That is fewer cases,
    not a sign that a higher score is less safe, so it must not pull the point down or nothing could ever pass."""
    data = [scored("defect", 0.02)] * 16 + [scored("clean", 0.2)] * 20 + [scored("clean", 0.9)] * 2
    found = policymarks.calibration(SETTINGS, data)
    shares = {row["cut"]: row["share"] for row in found["rows"]}
    assert shares[0.2] == 23 / 24 and shares[0.9] == 3 / 4
    assert found["recommended"] == [[0.05, 0.95]] and config_ok(found["recommended"])


def config_ok(points) -> bool:
    return calibration.check(points) is None


def test_a_share_that_falls_at_a_higher_cut_lowers_the_points_under_it_so_none_overstates():
    data = [scored("clean", 0.2)] * 10 + [scored("defect", 0.5)] * 4 + [scored("clean", 0.5)] * 2
    found = policymarks.calibration(FEW, data)
    shares = {row["cut"]: row["share"] for row in found["rows"]}
    assert shares[0.2] == 13 / 18 and shares[0.5] == 3 / 8
    assert found["recommended"] == [[0.05, 0.37]], "3/8 at 0.50 caps every point under it"
    assert config_ok(found["recommended"])


def test_too_few_cases_recommend_no_calibration_and_say_how_many():
    found = policymarks.calibration(SETTINGS, [scored("clean", 0.5)] * 5)
    assert (found["enough"], found["cases"], found["needed"], found["recommended"]) == (False, 5, 16, None)
    assert found["rows"][0] == {"cut": 0.05, "cases": 5, "safe": 5, "share": 6 / 7}
    assert policymarks.calibration(SETTINGS, [])["rows"][0]["share"] is None


@pytest.mark.parametrize("safe, unsafe, enough", [(16, 0, False), (40, 15, False), (0, 16, False), (15, 40, False),
                                                  (16, 16, True)])
def test_a_calibration_needs_enough_safe_and_enough_unsafe_cases(safe, unsafe, enough):
    """Sixteen clean cases and no defect gave [[0.05, 0.94]]: pasted, every score of 0.05 or more would pass."""
    data = ([scored("clean", 0.3)] * (safe // 2) + [scored("defect", 0.3, minor=True)] * (safe - safe // 2)
            + [scored("defect", 0.02)] * unsafe)
    found = policymarks.calibration(SETTINGS, data)
    assert found["enough"] is enough and (found["recommended"] is not None) is enough, found["recommended"]
    assert (found["safe"], found["unsafe"], found["needed"]) == (safe, unsafe, 16)
    assert len(found["rows"]) == 19, "the table is shown either way"
