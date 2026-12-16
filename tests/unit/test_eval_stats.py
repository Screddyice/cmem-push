from cmem_push import evalstats


def row(case, reviewer, label="defect", category="tenant-scope", error="", seconds=4.0, score=0.3, **more):
    base = {"case_id": case, "reviewer": reviewer, "label": label, "category": category, "model": "m-1", "error": error,
            "named": None, "caught": None, "evidence_match": None, "false_alarm": None, "noise": 0,
            "score": None if error else score, "seconds": seconds}
    if not error and label == "defect":
        base.update(named=False, caught=False, evidence_match=False, false_alarm=False)
    if not error and label == "clean":
        base.update(false_alarm=False)
    return {**base, **more}


ROWS = [
    row("d1", "devin", named=True, caught=True, evidence_match=True, seconds=2.0, score=0.1),
    row("d2", "devin", named=True, caught=False, evidence_match=False, seconds=6.0, score=0.5),   # seen, not stopped
    row("d3", "devin", category="logic-edge", seconds=10.0, score=0.9),                             # missed
    row("d4", "devin", category="logic-edge", error="timed out after 150s", seconds=150.0),
    row("c1", "devin", label="clean", category="refactor-move", false_alarm=True, noise=2, score=0.2),
    row("c2", "devin", label="clean", category="bounded-retry", noise=1, score=0.8),
    row("d1", "codex", named=True, caught=True, evidence_match=True, model="gpt-x"),
    row("c1", "codex", label="clean", category="refactor-move", error="reply was not a valid review"),
]


def test_each_reviewer_gets_both_catch_rates_and_an_error_is_a_miss_only_in_the_second():
    devin = evalstats.by_reviewer(ROWS)["devin"]
    assert (devin["cases"], devin["answered"], devin["errors"], devin["availability"]) == (6, 5, 1, 5 / 6)
    assert (devin["defects"], devin["defects_answered"], devin["caught"]) == (4, 3, 1)
    assert devin["catch_answered"] == 1 / 3 and devin["catch_all"] == 1 / 4
    assert devin["seen_not_stopped"] == 1 and devin["evidence"] == 1 and devin["evidence_rate"] == 1 / 3
    assert devin["disagree"] == ["d2"], "JEV said named and no evidence phrase was there"
    assert (devin["clean"], devin["clean_answered"], devin["false_alarms"], devin["noise"]) == (2, 2, 1, 3)
    assert devin["false_alarm_rate"] == 0.5 and devin["median_seconds"] == 4.0
    assert devin["score_defect"] == 0.5 and devin["score_clean"] == 0.5 and devin["models"] == ["m-1"]


def test_a_reviewer_with_nothing_to_divide_by_gets_none_not_zero():
    codex = evalstats.by_reviewer(ROWS)["codex"]
    assert codex["catch_all"] == 1.0 and codex["false_alarm_rate"] is None and codex["score_clean"] is None
    assert codex["clean"] == 1 and codex["clean_answered"] == 0 and codex["availability"] == 0.5
    assert evalstats.by_reviewer([]) == {}
    only_errors = evalstats.by_reviewer([row("d1", "grok", error="no reply")])["grok"]
    assert only_errors["catch_answered"] is None and only_errors["catch_all"] == 0.0
    assert only_errors["median_seconds"] is None and only_errors["availability"] == 0.0


def test_each_defect_category_counts_catches_per_reviewer_over_every_case_asked():
    found = evalstats.by_category(ROWS)
    assert list(found) == ["logic-edge", "tenant-scope"], "clean cases have no catch rate"
    assert found["tenant-scope"] == {"devin": {"cases": 2, "answered": 2, "caught": 1},
                                     "codex": {"cases": 1, "answered": 1, "caught": 1}}
    assert found["logic-edge"] == {"devin": {"cases": 2, "answered": 1, "caught": 0}}


def test_latest_keeps_the_newest_answer_for_each_case_and_reviewer():
    old, new = row("d1", "devin", caught=False), row("d1", "devin", caught=True)
    assert evalstats.latest([old, row("d2", "devin"), new]) == [row("d2", "devin"), new]


def test_the_printed_summary_says_what_was_measured_and_flags_what_disagrees():
    text = evalstats.render(evalstats.summary(ROWS), {"grok": "usage limit"})
    for part in ("devin", "caught 1/3 of the defects it answered (33%)", "1/4 of all defects (25%)",
                 "seen, not stopped: 1", "evidence phrase in 1/3 (33%)", "JEV and the evidence phrases disagree on: d2",
                 "false alarms 1/2 (50%)", "noise 3", "median 4.0s", "answered 5/6 (83%)",
                 "median score 0.50 on defects, 0.50 on clean", "tenant-scope", "devin 1/2", "codex 1/1",
                 "grok: skipped, not measured (usage limit)"):
        assert part in text, part
    assert "codex" in text and "false alarms none answered" in text
    assert evalstats.render(evalstats.summary([]), {}) == "no results"
