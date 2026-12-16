"""End to end: `cmem-push policy` through the real CLI on a ledger the test fills."""
import json

import pytest

from cmem_push import ledger, records
from unit.test_policy_rank import answers

REPO = "acme/widget"


@pytest.fixture
def policy(git_repo, run_cli):
    def run(*flags):
        code, out, err = run_cli("policy", *flags, "--json", cwd=git_repo.path)
        return code, json.loads(out), err
    return run


def seed(rows):
    run = records.start_eval_run("review", 24, sorted({row["reviewer"] for row in rows}))
    for row in rows:
        records.add_eval_result(run, row.pop("case_id"), row.pop("label"), row.pop("reviewer"), **row)


def review_runs(size, count, timed_out=0):
    for at in range(count):
        ledger.record_run("review", REPO, "feat/x", "a" * 40, "2026-12-01T00:00:00+00:00", 1000, "ok",
                          {"diff_bytes": size, "timed_out": ["devin"] if at < timed_out else []})


def test_policy_recommends_an_order_a_pass_mark_and_a_size_limit_with_the_evidence(policy, fake_gh, git_repo):
    missed = answers("devin", caught=14) + answers("codex", caught=10, alarms=3, seconds=90.0)
    for row in missed:
        if row["label"] == "defect" and not row["caught"]:
            row["score"] = 0.7
    seed(missed + answers("grok", defects=4, caught=4, clean=2, alarms=0))
    review_runs(4000, 10), review_runs(18000, 10, timed_out=1), review_runs(30000, 10, timed_out=4)
    before = sorted(path.name for path in git_repo.path.iterdir())
    code, answer, err = policy()
    assert code == 0, err
    assert answer["changes"] == "nothing" and answer["repo"] == REPO
    reviewers = answer["reviewers"]
    assert reviewers["enough"] is True and reviewers["order"] == ["devin", "codex", "grok"]
    assert reviewers["detail"]["grok"]["status"] == "not enough data" and reviewers["detail"]["devin"]["caught"] == 14
    marks = answer["threshold"]
    assert (marks["enough"], marks["defects"], marks["clean"]) == (True, 36, 18), "every reviewer's answers count"
    assert marks["cuts"][0]["cut"] == 0.05 and marks["cuts"][9]["unsafe"] == 8 and marks["cuts"][14]["unsafe"] == 0
    assert marks["recommended"] == 0.75
    assert marks["configured"]["cut"] == 0.8 and marks["configured"]["meets"] is True
    limit = answer["size_limit"]
    assert limit["recommended"] == 20000 and limit["stopped_at"]["up_to"] == 35000
    assert limit["configured"] == {"diff_bytes": 35000, "piece_bytes": 28000}
    for part in ("Nothing is changed", "recommended order: devin, codex, grok",
                 "devin", "utility 0.61", "catch 14/16", "false alarms 1/8", "median 40.0s",
                 "grok", "not enough data: 6 of 16 cases",
                 "0.50  8/36 (22%)", "0.75  0/36 (0%)", "meets both limits",
                 "recommended pass mark: 0.75", "configured pass mark 0.80: unsafe passes 0/36 (0%), clean blocked 4/18 (22%)",
                 "recommended size limit: 20,000 bytes", "stopped at up to 35,000 bytes: 10 of 14 asks answered (71%)",
                 "configured: limits.diff_bytes 35,000, limits.piece_bytes 28,000"):
        assert part in err, part
    assert sorted(path.name for path in git_repo.path.iterdir()) == before and fake_gh.calls() == []


def test_with_too_little_data_every_answer_says_so_with_the_count_it_has_and_needs(policy):
    seed(answers("devin", defects=10, caught=9, clean=5))
    review_runs(4000, 3)
    code, answer, err = policy()
    assert code == 0, err
    assert answer["reviewers"] == {**answer["reviewers"], "enough": False, "order": None, "ranked": 0, "needed": 2}
    assert answer["threshold"]["recommended"] is None and answer["size_limit"]["recommended"] is None
    assert answer["calibration"]["recommended"] is None and answer["calibration"]["cases"] == 15
    assert ("not enough data: 5 safe and 10 unsafe scored answers, 16 of each needed, so no review.calibration is "
            "recommended") in err
    for part in ("reviewer order: not enough data: 0 of the 2 ranked reviewers an order needs",
                 "devin", "not enough data: 15 of 16 cases",
                 "pass mark: not enough data: 10 blocking-defect answers and 5 clean answers, 16 of each needed",
                 "size limit: not enough data: 0 asks at a known diff size in bands of 5 or more, 16 needed"):
        assert part in err, part
    assert "recommended pass mark" not in err and "recommended order" not in err


def test_an_empty_ledger_and_a_cut_nobody_meets(policy):
    code, answer, err = policy()
    assert code == 0 and answer["reviewers"]["detail"] == {} and "no reviewer has been measured" in err
    assert "calibration: not enough data: no review eval run is recorded" in err
    rows = answers("devin", caught=8, alarms=8) + answers("codex", caught=8, alarms=8)
    for row in rows:
        row["score"] = 0.99 if row["label"] == "defect" else 0.1
    seed(rows)
    code, answer, err = policy()
    assert code == 0 and answer["threshold"]["enough"] is True and answer["threshold"]["recommended"] is None
    assert "no cut meets both limits, so no pass mark is recommended" in err


def test_policy_is_blocked_when_the_ledger_cannot_be_read(run_cli, git_repo, sandbox):
    blocker = sandbox / "a-file"
    blocker.write_text("")
    code, out, _ = run_cli("policy", "--json", cwd=git_repo.path, env={"CMEM_PUSH_HOME": str(blocker)})
    assert code == 3 and json.loads(out)["ok"] is False


def test_policy_says_whether_later_rounds_pay_and_which_solver_verifies_most(policy):
    for pr in range(1, 21):
        records.add_review(REPO, pr, "s1", "devin", score=0.6, seconds=30.0)
        records.add_review(REPO, pr, "s1", "codex", round=2, score=0.9 if pr <= 4 else 0.6, seconds=45.0)
        if pr > 4:  # the first four passed in round two and had no third
            records.add_review(REPO, pr, "s1", "grok", round=3, score=0.6, seconds=60.0)
    records.add_review("acme/elsewhere", 1, "zz", "devin", score=0.1)
    for attempt in range(16):
        records.add_resolution(REPO, 1, "s1", "merge", attempt=attempt + 1, solver="swe-2", verified=attempt < 12)
        records.add_resolution("acme/elsewhere", 2, "t1", "gaps", attempt=attempt + 1, solver="gpt-x", verified=attempt < 8)
    records.add_resolution(REPO, 1, "s1", "merge", solver="opus", verified=True)
    code, answer, err = policy()
    assert code == 0, err
    assert answer["rounds"]["2"] == {**answer["rounds"]["2"], "heads": 20, "changed": 4, "verdict": "pays",
                                     "seconds_per_change": 225.0}
    assert answer["rounds"]["3"]["verdict"] == "never pays" and answer["rounds"]["3"]["heads"] == 16
    assert answer["solvers"]["best"] == "swe-2" and answer["solvers"]["solvers"]["gpt-x"]["attempts"] == 16
    for part in ("extra rounds (pass mark 0.80)",
                 "round 2: pays: it changed the result on 4 of 20 heads (0 first blocking findings, 4 results turned "
                 "around), 225.0s per change",
                 "round 3: never pays: 16 heads reached it and it changed none, 960.0s spent",
                 "solvers: swe-2 verifies most often", "swe-2", "12 of 16 resolutions verified (75%)",
                 "gpt-x", "8 of 16 resolutions verified (50%)", "opus", "not enough data: 1 of 16 attempts"):
        assert part in err, part


def test_no_later_round_and_no_resolution_are_not_enough_data(policy):
    records.add_review(REPO, 1, "s1", "devin", score=0.6)
    records.add_review(REPO, 1, "s1", "codex", round=2, score=0.9)
    code, answer, err = policy()
    assert code == 0 and answer["solvers"]["best"] is None and answer["rounds"]["2"]["verdict"] == "not enough data"
    assert "round 2: not enough data: 1 of 16 heads" in err
    assert "solvers: not enough data: no resolution with a solver is recorded" in err


def test_policy_recommends_a_calibration_from_the_newest_eval_run_with_the_counts_behind_it(policy):
    old = answers("devin", caught=0)
    for row in old:
        row["score"] = 0.95  # an older run that would say every high score is unsafe is not read
    seed(old)
    rows = answers("devin", caught=16, alarms=0) + answers("codex", caught=16, alarms=0, prefix="more")
    seed(rows)
    code, answer, err = policy("--json")
    assert code == 0, err
    found = answer["calibration"]
    assert (found["cases"], found["enough"], found["configured"]) == (48, True, [])
    at_05, = (row for row in found["rows"] if row["cut"] == 0.05)
    assert (at_05["cases"], at_05["safe"]) == (48, 16) and found["rows"][-1]["share"] is None
    assert found["recommended"] == [[0.05, 0.34], [0.35, 0.94]]
    for part in ("calibration (eval run 2, 48 scored answers", "0.95     0      0     -, no case",
                 'ready to paste: "calibration": [[0.05, 0.34], [0.35, 0.94]]',
                 "configured review.calibration: none, so the raw score is what is compared"):
        assert part in err, part
