"""End to end: `cmem-push bench` through the real CLI on a ledger the test fills."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from cmem_push import ledger

REPO = "acme/widget"


def ago(**span) -> str:
    return (datetime.now(timezone.utc) - timedelta(**span)).isoformat(timespec="seconds")


def record(command="pr", outcome="ok", seconds=10.0, steps=(), started=None, repo=REPO, sha="a" * 40, **detail):
    names = [{"name": name, "seconds": took, "outcome": how} for name, took, how in steps]
    return ledger.record_run(command, repo, "feat/x", sha, started or ago(days=1), int(seconds * 1000), outcome,
                             {"steps": names, **detail})


@pytest.fixture
def bench(git_repo, run_cli):
    def run(*flags):
        code, out, err = run_cli("bench", *flags, "--json", cwd=git_repo.path)
        return code, json.loads(out), err
    return run


def test_bench_reports_each_command_and_step_and_flags_the_step_that_never_fires(bench, run_cli, git_repo):
    for at in range(20):
        record(seconds=60 + at, steps=[("lint", 2.0, "ok"), ("test", 12.0, "ok"), ("e2e", 45.0, "ok")])
    record(outcome="failed", seconds=20, steps=[("lint", 2.0, "ok"), ("test", 18.0, "failed")])
    record("stage", seconds=4), record("stage", outcome="blocked", seconds=8)
    record(seconds=9999, started=ago(days=45)), record(seconds=9999, repo="acme/elsewhere")
    code, answer, err = bench()
    assert code == 0, err
    assert answer["repo"] == REPO and answer["runs"] == 23 and answer["span"] == "30d" and answer["need"] == 20
    assert answer["commands"]["pr"] == {"runs": 21, "outcomes": {"ok": 20, "failed": 1, "blocked": 0},
                                        "median_seconds": 69.0, "p90_seconds": 77.0, "enough": True}
    assert answer["commands"]["stage"]["enough"] is False
    assert answer["steps"]["pr/test"]["failed"] == 1 and answer["steps"]["pr/test"]["seconds_per_failure"] == 258.0
    assert [flag["text"] for flag in answer["flags"]] == ["never fires: pr/e2e ran 20 times, failed nothing, median 45.0s"]
    assert answer["not_enough"] == ["stage: 2 of 20 runs", "merged PRs: 0 of 20"]
    code, text, _ = run_cli("bench", cwd=git_repo.path)
    assert code == 0
    for part in ("acme/widget: 24 runs in the last 30d", "pr", "21 runs", "ok 20", "failed 1", "median 69.0s",
                 "p90 77.0s", "pr/test", "258.0s per failure caught", "pr/lint", "caught nothing",
                 "never fires: pr/e2e ran 20 times, failed nothing, median 45.0s",
                 "not enough data: bench: 1 of 20 runs", "stage: 2 of 20 runs"):
        assert part in text, part


def test_since_narrows_the_window_and_a_bad_span_is_a_usage_error(bench):
    record(started=ago(days=3)), record(started=ago(hours=2))
    assert bench("--since", "1w")[1]["runs"] == 2
    code, answer, _ = bench("--since", "12h")
    assert code == 0 and answer["runs"] == 1 + 1, "the newer pr run and the bench run before this one"
    code, answer, _ = bench("--since", "soon")
    assert code == 2 and "--since" in answer["error"]


def test_an_empty_ledger_is_not_enough_data_and_never_a_clean_result(bench, run_cli, git_repo):
    code, answer, err = bench()
    assert code == 0, err
    assert answer["runs"] == 0 and answer["commands"] == {} and answer["flags"] == []
    code, text, _ = run_cli("bench", cwd=git_repo.path)
    assert "not enough data" in text and "no waste" not in text and "20" in text


def test_steps_that_cannot_be_read_are_counted_out_loud(bench):
    ledger.record_run("pr", REPO, "feat/x", "b" * 40, ago(days=1), 1000, "ok", {"steps": "lint"})
    code, answer, err = bench()
    assert code == 0 and answer["unreadable_steps"] == 1 and "1 step record could not be read" in err


def test_bench_is_blocked_when_the_ledger_cannot_be_read(run_cli, git_repo, sandbox):
    blocker = sandbox / "a-file"
    blocker.write_text("")
    code, out, _ = run_cli("bench", "--json", cwd=git_repo.path, env={"CMEM_PUSH_HOME": str(blocker)})
    assert code == 3 and json.loads(out)["ok"] is False


def test_bench_reports_on_review_rounds_heads_reviewers_sizes_findings_and_cost(bench, run_cli, git_repo):
    from cmem_push import records
    first = record("review", outcome="failed", diff_bytes=4000, jev_cost=0.004, jev_calls=3)
    second = record("review", diff_bytes=30000, timed_out=["grok"], jev_cost=0.002, jev_calls=2)
    record("review", outcome="blocked", diff_bytes=30000, timed_out=["grok", "codex"])
    records.add_review(REPO, 7, "s1", "devin", blocking=0, score=0.6, seconds=30.0, run_id=first, cost=0.01,
                       findings=["[minor] a typo", "[minor] a name"])
    blocked = records.add_review(REPO, 7, "s1", "codex", round=2, score=0.2, seconds=50.0, run_id=first,
                                 findings=["[blocking] the delete has no tenant filter"])
    records.set_finding_outcome(records.reviews(REPO, 7)[1]["findings"][0]["id"], "fixed")
    records.add_review(REPO, 7, "s2", "devin", score=0.9, seconds=20.0, run_id=second)
    records.add_review(REPO, 7, "s2", "codex", score=0.9, seconds=25.0, run_id=second)
    records.add_review("acme/elsewhere", 1, "zz", "devin", score=0.1)
    code, answer, err = bench()
    assert code == 0 and blocked, err
    review = answer["review"]
    assert review["threshold"] == 0.8 and review["prs"] == 1 and review["rounds_per_pr"] == {"median": 3, "max": 3}
    assert review["heads_to_pass"] == {"passed": 1, "median": 2, "max": 2, "not_passed": 0}
    assert review["later_rounds"] == {"heads": 1, "rounds": 1, "new_blocking": 1, "changed_decision": 0, "seconds": 50.0}
    assert review["reviewers"]["grok"]["timed_out"] == 2 and review["reviewers"]["devin"]["answered"] == 2
    assert [(b["up_to"], b["asked"], b["timed_out"]) for b in review["sizes"]] == [(5000, 2, 0), (35000, 5, 3)]
    assert review["findings"] == {"fixed": 1, "dismissed": 0, "open": 2}
    assert review["cost"] == {"jev_cost": 0.006, "jev_cost_from_rows": 0, "jev_calls": 5, "runs_without_jev_cost": 1,
                              "reviewer_cost": None, "reviewer_cost_measured": False}
    assert "reviewers $" not in err and "0.0100" not in err  # the row's JEV share is not shown again as reviewers
    assert [flag["flag"] for flag in answer["flags"]] == ["duplicate work"]
    assert "review by devin: 2 of 20 asks" in answer["not_enough"]
    for part in ("review (pass mark 0.80)", "1 PR reviewed", "rounds per PR: median 3, most 3",
                 "heads to pass: 1 PR passed, median 2, most 2; 0 not passed",
                 "later rounds: 1 on 1 head, 50.0s; raised a first blocking finding 1 time, changed the decision 0 times",
                 "grok: answered 0, timed out 2 of 2 asks (100%)", "up to 35,000 bytes: 3 of 5 asks timed out",
                 "findings: 1 fixed, 0 dismissed, 2 open", "JEV $0.0060 in 5 calls",
                 "1 review run recorded no JEV cost", "reviewers not measured (their CLIs report no cost)", "duplicate work: PR #7 at s2 was reviewed 2 times in round 1"):
        assert part in err, part


def test_bench_without_reviews_says_so(bench):
    code, answer, err = bench()
    assert code == 0 and answer["review"]["prs"] == 0 and "review: none recorded in this window" in err


def test_bench_reports_the_flow_from_opened_to_staged_to_promoted(bench, fake_gh):
    from cmem_push import records
    records.add_pr_action(REPO, 7, "s2", "landed"), records.add_pr_action(REPO, 8, "t1", "landed")
    records.add_pr_action(REPO, 9, "u1", "held"), records.add_pr_action("acme/elsewhere", 1, "zz", "landed")
    fake_gh.rule("pr list", stdout=[{"number": 7, "createdAt": ago(hours=5).replace("+00:00", "Z")},
                                    {"number": 8, "createdAt": ago(hours=3)}, {"number": 9, "createdAt": ago(hours=1)}])
    record("promote", started=ago(hours=-2)), record("promote", started=ago(hours=-1), nothing_to_do=True)
    for _ in range(20):
        record("stage", scheduled=True, nothing_to_do=True)
    record("stage", scheduled=True), record("stage")
    code, answer, err = bench()
    assert code == 0, err
    flow = answer["flow"]
    assert flow["opened_from"] == "github" and flow["opened_to_staged"]["prs"] == 2
    assert flow["opened_to_staged"]["median_hours"] == pytest.approx(4.0, abs=0.05)
    assert flow["staged_to_promoted"]["prs"] == 2 and flow["not_promoted"] == 0
    assert flow["staged_to_promoted"]["median_hours"] == pytest.approx(2.0, abs=0.05)
    assert flow["scheduled"]["stage"] == {"scheduled": 21, "nothing_to_do": 20, "share": pytest.approx(20 / 21),
                                          "trigger_unknown": 1, "enough": True}
    assert "runs too often: stage had nothing to do in 20 of 21 scheduled runs (95%)" in [f["text"] for f in answer["flags"]]
    for part in ("opened to staged: 2 PRs, median 4.0h", "PR opening times from GitHub",
                 "staged to promoted: 2 PRs, median 2.0h", "stage: 21 scheduled runs, 20 with nothing to do (95%)",
                 "1 run with no trigger recorded"):
        assert part in err, part
    assert "--state all" in fake_gh.calls("pr list")[0]["joined"]


def test_without_github_the_opening_time_is_the_first_ledger_record_and_the_report_says_so(bench, fake_gh):
    from cmem_push import records
    records.add_review(REPO, 7, "s1", "devin", score=0.9)
    records.add_pr_action(REPO, 7, "s1", "landed")
    code, answer, err = bench()
    assert code == 0, err
    assert answer["flow"]["opened_from"].startswith("ledger") and answer["flow"]["opened_to_staged"]["prs"] == 1
    assert answer["flow"]["not_promoted"] == 1
    assert "PR opening times from the ledger's first record of each PR, because" in err
    assert "1 staged and not promoted" in err


def test_no_landed_pr_asks_github_nothing(bench, fake_gh):
    code, answer, err = bench()
    assert code == 0 and fake_gh.calls() == [] and answer["flow"]["opened_from"] == "not needed"
    assert "flow: no PR landed and no scheduled run recorded in this window" in err


def test_bench_lists_merged_prs_that_were_reverted_or_fixed_soon_after_as_a_heuristic(bench, git_repo):
    git_repo.commit("app/notes.py", "one\n", "Add notes (#12)")
    undone = git_repo.commit("app/export.py", "one\n", "Add export (#13)")
    git_repo.commit("app/notes.py", "two\n", "fix: notes crash (#16)")
    git_repo.git("revert", "--no-edit", undone)
    git_repo.git("push", "-q", "origin", "main:staging"), git_repo.git("fetch", "-q", "origin")
    git_repo.commit("app/local.py", "x\n", "Local only (#99)")
    code, answer, err = bench()
    assert code == 0, err
    found = answer["escapes"]
    assert found["read"] is True and found["ref"] == "origin/staging" and found["heuristic"] is True
    assert found["merged"] == 3 and found["escape_days"] == 7 and found["share"] == pytest.approx(2 / 3)
    assert [(e["pr"], e["kind"], e["files"]) for e in found["escaped"]] == [
        (12, "fixed", ["app/notes.py"]), (13, "reverted", ["app/export.py"])]
    assert "merged PRs: 3 of 20" in answer["not_enough"]
    for part in ("escapes (a heuristic: it reads commit subjects and changed files on origin/staging)",
                 "2 of 3 merged PRs (67%): 1 reverted, 1 followed within 7 days by a fix to the same code",
                 'PR #12 fixed 0.0 days later by', '"fix: notes crash (#16)" (app/notes.py)',
                 'PR #13 reverted 0.0 days later by'):
        assert part in err, part


def test_escapes_that_cannot_be_read_are_said_to_be_unread_never_none(bench, git_repo):
    (git_repo.path / ".cmem-push.json").write_text(json.dumps({"base": "release", "bench": {"escape_days": 3}}))
    code, answer, err = bench()
    assert code == 0, err
    assert answer["escapes"] == {"read": False, "heuristic": True, "why": "no branch release in this checkout"}
    assert "escapes: not read (no branch release in this checkout)" in err


def test_a_window_with_no_merged_pr_says_so(bench):
    code, answer, err = bench()
    assert code == 0 and answer["escapes"]["merged"] == 0 and answer["escapes"]["share"] is None
    assert "no merged PR on origin/staging in this window" in err
