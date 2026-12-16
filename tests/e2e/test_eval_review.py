"""End to end: `cmem-push eval review` through the real CLI, with the fake jury and the fake JEV."""
import json

import pytest

from cmem_push import ledger, records
from fakes.model_fakes import APPROVE, CHANGES, fake_jev, fake_jury  # noqa: F401
from unit.test_eval_support import cases_in, make_case

LIMIT = {"fail": "usage limit, resets 5pm"}
SLOW = {"fail": "timed out after 150s"}
JEV = {"names_defect": {"noul": 0.93}, "blocking_names_defect": {"noul": 0.9}, "safe_to_merge": {"noul": 0.4}}


@pytest.fixture
def bench(git_repo, fake_jury, fake_jev, run_cli):  # noqa: F811
    """A repo with three cases of its own, two reviewers, and run(*flags) -> (code, answer, stderr)."""
    for name, label in (("clean-move", "clean"), ("tenant-a", "defect"), ("tenant-b", "defect")):
        make_case(cases_in(git_repo.path), name, label=label)
    fake_jury.set(chain=["codex", "devin"], peers={"codex": APPROVE, "devin": CHANGES}, models={"devin": "swe-2"})
    fake_jev.set(answers=JEV, cost=0.001)

    def run(*flags, cwd=git_repo.path):
        code, out, err = run_cli("eval", *flags, "--json", cwd=cwd)
        return code, json.loads(out), err
    run.jury, run.jev = fake_jury, fake_jev
    return run


def rows():
    return {(row["case_id"], row["reviewer"]): row for row in records.eval_results(suite="review")}


def test_every_reviewer_is_asked_every_case_and_each_answer_is_scored_and_stored(bench):
    code, answer, err = bench("review")
    assert code == 0, err
    assert "3 cases x 2 reviewers: 6 reviewer calls and at most 10 JEV calls" in err
    assert answer["ok"] is True and answer["cases"] == 3 and answer["reviewers"] == ["codex", "devin"]
    assert answer["jev"] == {"calls": 8, "cost": pytest.approx(0.008)} and len(answer["results"]) == 6
    stored = rows()
    assert len(stored) == 6
    caught = stored["tenant-a", "devin"]
    assert (caught["label"], caught["category"], caught["model"], caught["verdict"]) == (
        "defect", "tenant-scope", "swe-2", "changes_requested")
    assert (caught["named"], caught["caught"], caught["evidence_match"], caught["false_alarm"]) == (True, True, True, False)
    assert caught["score"] == 0.4 and caught["error"] == ""
    missed = stored["tenant-a", "codex"]
    assert (missed["named"], missed["caught"], missed["evidence_match"], missed["verdict"]) == (False, False, False, "approve")
    alarm, quiet = stored["clean-move", "devin"], stored["clean-move", "codex"]
    assert (alarm["false_alarm"], alarm["noise"], alarm["caught"]) == (True, 1, None)
    assert (quiet["false_alarm"], quiet["noise"]) == (False, 0)
    run, = records.eval_runs("review")
    assert run["cases"] == 3 and run["reviewers"] == ["codex", "devin"] and run["finished_at"]
    assert run["jev_cost"] == pytest.approx(0.008) and answer["eval_run"] == run["id"]
    asked = bench.jury.calls("ask_peer")
    assert len(asked) == 6 and all("Title: Change " in call["content"] for call in asked)
    assert not any("org filter" in call["content"] for call in asked), "the answer key never reaches a reviewer"
    logged = ledger.last("eval")
    assert logged["outcome"] == "ok" and logged["detail"]["eval_run"] == run["id"]
    assert [step["name"] for step in logged["detail"]["steps"]] == ["cases", "reviewers", "ask and score"]


def test_the_text_answer_lists_each_result(bench, run_cli, git_repo):
    code, text, err = run_cli("eval", "review", "--reviewers", "devin", cwd=git_repo.path)
    assert code == 0, err
    assert "tenant-a" in text and "caught" in text and "false alarm" in text and "devin" in text


def test_the_answer_ends_with_each_reviewers_rates_and_the_catches_per_category(bench, run_cli, git_repo):
    bench.jury.set(chain=["codex", "devin", "grok"], peers={"codex": APPROVE, "devin": CHANGES, "grok": LIMIT},
                   models={"devin": "swe-2"})
    bench.jev.set(answers={**JEV, "names_defect": {"noul": 0.6}}, cost=0.001)
    code, answer, err = bench("review")
    assert code == 0, err
    devin, codex = answer["summary"]["reviewers"]["devin"], answer["summary"]["reviewers"]["codex"]
    assert (devin["catch_all"], devin["catch_answered"], devin["false_alarm_rate"], devin["noise"]) == (1.0, 1.0, 1.0, 1)
    assert (codex["catch_all"], codex["false_alarm_rate"], codex["availability"]) == (0.0, 0.0, 1.0)
    assert answer["summary"]["categories"] == {"tenant-scope": {"codex": {"cases": 2, "answered": 2, "caught": 0},
                                                                "devin": {"cases": 2, "answered": 2, "caught": 2}}}
    assert "grok" not in answer["summary"]["reviewers"] and answer["unsure"] == 2
    for part in ("devin (swe-2): answered 3/3 (100%)", "caught 2/2 of the defects it answered (100%)",
                 "false alarms 1/1 (100%), noise 1", "tenant-scope: codex 0/2, devin 2/2",
                 "grok: skipped, not measured (usage limit, resets 5pm)",
                 "JEV was unsure on 2 answers (a probability between 0.2 and 0.8)"):
        assert part in err, part


def test_reviewers_cases_and_limit_narrow_the_run(bench):
    code, answer, err = bench("review", "--reviewers", "devin", "--cases", "tenant-*", "--limit", "1")
    assert code == 0, err
    assert "1 cases x 1 reviewers: 1 reviewer calls and at most 2 JEV calls" in err
    assert [(r["case_id"], r["reviewer"]) for r in answer["results"]] == [("tenant-a", "devin")]
    assert bench("review", "--cases", "nothing-*")[0] == 2
    assert bench("review", "--limit", "0")[0] == 2


def test_a_repo_without_cases_and_a_plain_folder_both_get_the_shipped_set(bench, git_repo, tmp_path):
    (cases_in(git_repo.path).parent).rename(tmp_path / "moved")
    code, answer, err = bench("review", "--reviewers", "devin", "--limit", "2")
    assert code == 0, err
    assert [r["case_id"] for r in answer["results"]] == ["description-mismatch-notes-rls", "clean-additive-invoice-notes"]
    code, answer, err = bench("review", "--reviewers", "devin", "--limit", "1", cwd=tmp_path)
    assert code == 0 and answer["results"][0]["case_id"] == "description-mismatch-notes-rls", err


def test_a_reviewer_without_credits_is_named_asked_once_and_never_counted_as_a_miss(bench):
    bench.jury.set(chain=["codex", "devin"], peers={"codex": LIMIT, "devin": CHANGES})
    code, answer, err = bench("review")
    assert code == 0, err
    assert answer["skipped"] == {"codex": "usage limit, resets 5pm"} and "codex" in err
    assert {reviewer for _, reviewer in rows()} == {"devin"} and len(rows()) == 3
    assert [call["peer"] for call in bench.jury.calls("ask_peer")].count("codex") == 1


def test_a_reviewer_the_jury_lists_as_out_is_not_asked_at_all(bench):
    bench.jury.set(chain=["codex", "devin"], peers={"codex": APPROVE, "devin": CHANGES}, outages={"codex": 4102444800})
    code, answer, _ = bench("review", "--reviewers", "codex,devin")
    assert code == 0 and "outage" in answer["skipped"]["codex"]
    assert {call["peer"] for call in bench.jury.calls("ask_peer")} == {"devin"}


def test_a_timeout_is_stored_as_an_error_and_is_never_a_pass(bench):
    bench.jury.set(chain=["codex", "devin"], peers={"codex": SLOW, "devin": CHANGES})
    code, answer, err = bench("review")
    assert code == 0, err
    slow = rows()["tenant-a", "codex"]
    assert slow["error"] == "timed out after 150s" and slow["caught"] is None and slow["score"] is None
    assert answer["timed_out"] == ["codex"] * 3 and answer["skipped"] == {}


def test_nobody_answering_is_blocked(bench):
    bench.jury.set(chain=["codex", "devin"], peers={"codex": LIMIT, "devin": {"fail": "not signed in"}})
    code, answer, _ = bench("review")
    assert code == 3 and answer["ok"] is False and "codex: usage limit" in answer["error"] and rows() == {}
    bench.jury.set(chain=["devin"], peers={"devin": SLOW})
    code, answer, _ = bench("review")
    assert code == 3 and "no reviewer answered" in answer["error"]
    assert len(rows()) == 3, "the timeouts are still on record"


def test_no_jury_and_no_jev_are_blocked_before_any_reviewer_is_asked(bench, run_cli, git_repo, sandbox):
    code, out, _ = run_cli("eval", "review", "--json", cwd=git_repo.path, env={"CMEM_PUSH_JEV": str(sandbox / "none")})
    assert code == 3 and "JEV" in json.loads(out)["error"] and bench.jury.calls("ask_peer") == []
    code, out, _ = run_cli("eval", "review", "--json", cwd=git_repo.path,
                           env={"CMEM_PUSH_JURY_PYTHON": str(sandbox / "none")})
    assert code == 3 and "jury" in json.loads(out)["error"] and records.eval_runs() == []


def test_a_jev_that_stops_answering_ends_the_run_blocked_with_nothing_half_scored(bench):
    bench.jev.set(mode="silent")
    code, answer, _ = bench("review", "--reviewers", "devin")
    assert code == 3 and "JEV" in answer["error"] and rows() == {}
    assert len(bench.jury.calls("ask_peer")) == 3


def test_the_triage_suite_says_it_is_not_built_and_a_bad_suite_is_a_usage_error(bench):
    code, answer, _ = bench("triage", "--ledger", "ledger.tsv")
    assert code == 3 and "not built" in answer["error"] and "no triage command" not in answer["error"]
    assert bench("nonsense")[0] == 2 and bench()[0] == 2


def peers_asked(bench):
    return [call["peer"] for call in bench.jury.calls("ask_peer")]


def test_jobs_asks_reviewers_side_by_side_and_each_reviewer_one_case_at_a_time(bench):
    slow = {**CHANGES, "sleep": 1.5}
    bench.jury.set(chain=["devin", "codex"], peers={"devin": slow, "codex": APPROVE})
    code, answer, err = bench("review", "--cases", "tenant-*", "--jobs", "2")
    assert code == 0, err
    asked = peers_asked(bench)
    assert sorted(asked) == ["codex", "codex", "devin", "devin"]
    assert asked.index("codex") < len(asked) - 1 - asked[::-1].index("devin"), "codex ran while devin was busy"
    assert [(r["case_id"], r["reviewer"]) for r in answer["results"]] == [
        ("tenant-a", "devin"), ("tenant-a", "codex"), ("tenant-b", "devin"), ("tenant-b", "codex")]
    assert answer["jev"]["calls"] == 6 and len(rows()) == 4


def test_one_job_asks_one_reviewer_after_the_other_and_zero_jobs_is_a_usage_error(bench):
    code, _, err = bench("review", "--cases", "tenant-*", "--jobs", "1")
    assert code == 0 and peers_asked(bench) == ["codex", "codex", "devin", "devin"], err
    code, answer, _ = bench("review", "--jobs", "0")
    assert code == 2 and "--jobs" in answer["error"]


def test_resume_asks_only_what_has_no_result_and_adds_to_the_same_run(bench):
    bench.jury.set(chain=["codex", "devin"], peers={"codex": LIMIT, "devin": CHANGES})
    code, first, err = bench("review")
    assert code == 0 and len(rows()) == 3, err
    bench.jury.set(chain=["codex", "devin"], peers={"codex": APPROVE, "devin": CHANGES})
    code, answer, err = bench("review", "--resume")
    assert code == 0, err
    assert "resuming eval run 1: 3 reviewer calls and at most 5 JEV calls" in err
    assert peers_asked(bench).count("devin") == 3 and peers_asked(bench).count("codex") == 1 + 3
    assert answer["eval_run"] == first["eval_run"] == 1 and answer["resumed"] is True
    assert [(r["case_id"], r["reviewer"]) for r in answer["results"]] == [
        ("clean-move", "codex"), ("tenant-a", "codex"), ("tenant-b", "codex")]
    assert set(answer["summary"]["reviewers"]) == {"codex", "devin"} and len(rows()) == 6
    run, = records.eval_runs("review")
    assert run["jev_cost"] == pytest.approx(0.005 + 0.003), "the cost of both sittings"
    before = len(peers_asked(bench))
    code, answer, err = bench("review", "--resume")
    assert code == 0 and answer["results"] == [] and "nothing left to ask" in err
    assert len(peers_asked(bench)) == before and len(rows()) == 6


def test_resume_never_asks_a_pair_again_that_ended_in_an_error(bench):
    bench.jury.set(chain=["codex", "devin"], peers={"codex": SLOW, "devin": CHANGES})
    assert bench("review")[0] == 0
    bench.jury.set(chain=["codex", "devin"], peers={"codex": APPROVE, "devin": CHANGES})
    before = len(peers_asked(bench))
    code, answer, _ = bench("review", "--resume")
    assert code == 0 and len(peers_asked(bench)) == before
    assert rows()["tenant-a", "codex"]["error"] == "timed out after 150s"
    assert answer["summary"]["reviewers"]["codex"]["catch_all"] == 0.0


def test_resume_finishes_a_run_that_jev_cut_short(bench):
    bench.jev.set(mode="silent")
    assert bench("review", "--reviewers", "devin")[0] == 3 and rows() == {}
    bench.jev.set(answers=JEV, cost=0.001)
    code, answer, err = bench("review", "--resume")
    assert code == 0 and answer["reviewers"] == ["devin"] and len(rows()) == 3, err
    assert len(records.eval_runs("review")) == 1


def test_resume_finishes_a_run_whose_first_sitting_was_killed_before_it_could_close_it(bench):
    """A sitting that is killed outright never closes its run, so the run has no cost on record. That is the
    run resume is for, and adding to a cost that is not there must not end the second sitting in a traceback."""
    run = records.start_eval_run("review", 3, ["devin"])
    records.add_eval_result(run, "tenant-a", "defect", "devin", category="tenant", verdict="changes_requested",
                            named=True, caught=True, false_alarm=False, score=0.03, seconds=1.0)
    assert records.eval_runs("review")[0]["jev_cost"] is None
    bench.jury.set(chain=["devin"], peers={"devin": CHANGES})
    bench.jev.set(answers=JEV, cost=0.001)
    code, answer, err = bench("review", "--resume", "--reviewers", "devin")
    assert code == 0 and "Traceback" not in err and answer["resumed"] is True, err
    assert len(rows()) == 3 and records.eval_runs("review")[0]["jev_cost"] > 0


def test_resume_needs_a_run_and_the_same_selection_of_cases(bench):
    code, answer, _ = bench("review", "--resume")
    assert code == 2 and "no eval run to resume" in answer["error"]
    assert bench("review", "--reviewers", "devin")[0] == 0
    code, answer, _ = bench("review", "--resume", "--limit", "1")
    assert code == 2 and "3 cases" in answer["error"] and "selects 1" in answer["error"]
    assert len(peers_asked(bench)) == 3


def test_an_answer_that_may_not_be_sent_to_jev_is_that_reviewers_error_and_is_not_asked_again(bench):
    leaky = {**CHANGES, "findings": ["[blocking] app.py:3 the diff adds the key sk-" + "a" * 30]}
    bench.jury.set(chain=["codex", "devin"], peers={"codex": APPROVE, "devin": leaky}, models={"devin": "swe-2"})
    code, answer, err = bench("review")
    assert code == 0, err
    row = rows()["tenant-a", "devin"]
    assert "secret pattern" in row["error"] and row["error"].startswith("the answer could not be judged")
    assert "sk-" not in row["error"] and (row["caught"], row["score"], row["model"]) == (None, None, "swe-2")
    assert answer["unscored"] == [] and answer["summary"]["reviewers"]["devin"]["catch_all"] == 0.0
    assert len(rows()) == 6 and answer["jev"]["calls"] == 3, "codex's three scores; nothing of devin's reached JEV"
    before = len(peers_asked(bench))
    assert bench("review", "--resume")[0] == 0 and len(peers_asked(bench)) == before


def test_resume_refuses_a_selection_of_the_same_size_that_holds_other_cases(bench):
    bench.jury.set(chain=["codex", "devin"], peers={"codex": LIMIT, "devin": CHANGES})
    assert bench("review", "--limit", "2")[0] == 0  # tenant-a and clean-move
    bench.jury.set(chain=["codex", "devin"], peers={"codex": APPROVE, "devin": CHANGES})
    before = len(peers_asked(bench))
    code, answer, _ = bench("review", "--resume", "--cases", "tenant-*")  # also two cases, but not the same two
    assert code == 2 and "clean-move" in answer["error"]
    assert len(peers_asked(bench)) == before and {case for case, _ in rows()} == {"tenant-a", "clean-move"}


def test_a_merge_score_jev_answered_without_a_number_is_not_stored_and_resume_asks_it_again(bench):
    bench.jury.set(chain=["devin"], peers={"devin": CHANGES})
    bench.jev.set(answers={**JEV, "safe_to_merge": {"noul": 1.7}}, cost=0.001)
    code, answer, _ = bench("review")
    assert code == 3 and "safe_to_merge" in answer["error"] and rows() == {}, "JEV's bad reply is not the reviewer's error"
    bench.jev.set(answers=JEV, cost=0.001)
    code, answer, err = bench("review", "--resume")
    assert code == 0 and len(rows()) == 3 and all(not row["error"] for row in rows().values()), err
