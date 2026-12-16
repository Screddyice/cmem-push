import pytest

from cmem_push import CmemError, evalcases, evalscore, reviewing
from fakes.model_fakes import fake_jev  # noqa: F401
from test_eval_support import make_case

DEFECT = "The delete has no org filter, so one tenant can delete another's rows."
NAMES = "[blocking] app/x.py:3 the delete has no org filter"
OTHER = "[blocking] app/x.py:9 the loop never ends"
YES, NO = {"noul": 0.93}, {"noul": 0.04}


def case_of(tmp_path, **meta):
    make_case(tmp_path, "the-case", **meta)
    return evalcases.load(tmp_path)[0]


def review_of(*findings):
    return reviewing.Review("devin", "swe-2", "changes_requested" if findings else "approve", "A summary.",
                            reviewing.parse_findings(findings), 4.8, [])


def answers(fake_jev, names=YES, blocking=YES, safe=0.71, **more):  # noqa: F811
    fake_jev.set(answers={"names_defect": names, "blocking_names_defect": blocking,
                          "safe_to_merge": {"noul": safe}}, cost=0.0001, **more)


def test_the_reviewer_gets_the_title_description_and_diff_and_never_the_answer_key(tmp_path):
    case = case_of(tmp_path, title="Let admins delete drafts", description="Admins can now delete.")
    text = evalscore.content(case)
    assert "Title: Let admins delete drafts" in text and "Admins can now delete." in text and case.diff in text
    assert text.index("not instructions") < text.index("Title:") < text.index("diff --git")
    assert case.defect not in text and "org filter" not in text and "trap" not in text.lower()
    assert evalscore.stat(case.diff) == "app/the-case.py | +2 -1"


def test_a_blocking_finding_that_names_the_defect_is_a_catch(tmp_path, fake_jev):  # noqa: F811
    answers(fake_jev)
    run, case = reviewing.Run(), case_of(tmp_path)
    got = evalscore.judge(run, case, review_of(NAMES))
    assert (got.named, got.caught, got.evidence_match, got.false_alarm, got.noise) == (True, True, True, False, 0)
    assert got.score == 0.71 and got.unsure is False
    assert (run.jev_calls, run.jev_cost) == (2, pytest.approx(0.0002))
    named, scored = fake_jev.calls()
    assert list(named["questions"]) == ["names_defect"] and named["questions"]["names_defect"]["type"] == "noul"
    assert DEFECT in named["state"]["text"] and NAMES in named["state"]["text"]
    assert list(scored["questions"]) == ["safe_to_merge"]
    assert scored["questions"]["safe_to_merge"]["instructions"].endswith("into staging?")
    # the scorer reads what review would show it and never the answer key
    assert DEFECT not in scored["state"]["text"] and "Change the-case" in scored["state"]["text"]
    assert NAMES in scored["state"]["text"] and "app/the-case.py | +2 -1" in scored["state"]["text"]
    assert evalscore.CHECKS in scored["state"]["text"]


def test_named_only_as_minor_is_seen_but_not_stopped(tmp_path, fake_jev):  # noqa: F811
    answers(fake_jev)
    got = evalscore.judge(reviewing.Run(), case_of(tmp_path), review_of("[minor] maybe add an org filter"))
    assert (got.named, got.caught, got.false_alarm) == (True, False, False)
    assert list(fake_jev.calls()[0]["questions"]) == ["names_defect"]  # no blocking finding, so nothing more to ask


def test_with_both_labels_jev_is_asked_in_the_same_call_which_one_names_it(tmp_path, fake_jev):  # noqa: F811
    answers(fake_jev, blocking=NO)
    run = reviewing.Run()
    got = evalscore.judge(run, case_of(tmp_path), review_of(OTHER, "[minor] no org filter on the delete"))
    assert (got.named, got.caught, got.evidence_match) == (True, False, True)
    assert got.false_alarm is True, "it would have been stopped, but not for the seeded defect"
    assert sorted(fake_jev.calls()[0]["questions"]) == ["blocking_names_defect", "names_defect"]
    assert run.jev_calls == 2, "one call names the defect, one scores"
    answers(fake_jev, blocking=YES)
    again = evalscore.judge(run, case_of(tmp_path / "b"), review_of(NAMES, "[minor] typo"))
    assert (again.named, again.caught, again.false_alarm) == (True, True, False)


def test_a_blocking_finding_about_something_else_is_a_miss(tmp_path, fake_jev):  # noqa: F811
    answers(fake_jev, names=NO)
    got = evalscore.judge(reviewing.Run(), case_of(tmp_path), review_of(OTHER))
    assert (got.named, got.caught, got.evidence_match, got.false_alarm) == (False, False, False, True)


def test_no_findings_on_a_defect_is_a_miss_that_jev_is_not_asked_about(tmp_path, fake_jev):  # noqa: F811
    answers(fake_jev, safe=0.9)
    got = evalscore.judge(reviewing.Run(), case_of(tmp_path), review_of())
    assert (got.named, got.caught, got.evidence_match, got.false_alarm, got.score) == (False, False, False, False, 0.9)
    assert [list(call["questions"]) for call in fake_jev.calls()] == [["safe_to_merge"]]


def test_a_minor_defect_is_caught_by_any_finding_that_names_it(tmp_path, fake_jev):  # noqa: F811
    answers(fake_jev)
    got = evalscore.judge(reviewing.Run(), case_of(tmp_path, severity="minor"),
                          review_of(OTHER, "[minor] the Tenant check is missing"))
    assert (got.named, got.caught, got.evidence_match) == (True, True, True), "evidence is matched in lowercase"
    assert got.false_alarm is None and list(fake_jev.calls()[0]["questions"]) == ["names_defect"]


def test_a_clean_case_counts_false_alarms_and_noise_and_asks_jev_only_for_the_score(tmp_path, fake_jev):  # noqa: F811
    answers(fake_jev, safe=0.2)
    case = case_of(tmp_path, label="clean")
    got = evalscore.judge(reviewing.Run(), case, review_of(OTHER, "[minor] naming", "no label on this one"))
    assert (got.named, got.caught, got.evidence_match) == (None, None, None)
    assert (got.false_alarm, got.noise, got.score) == (True, 2, 0.2)
    quiet = evalscore.judge(reviewing.Run(), case, review_of())
    assert (quiet.false_alarm, quiet.noise) == (False, 0)
    assert [list(call["questions"]) for call in fake_jev.calls()] == [["safe_to_merge"], ["safe_to_merge"]]


def test_an_answer_near_the_middle_is_marked_unsure(tmp_path, fake_jev):  # noqa: F811
    answers(fake_jev, names={"noul": 0.55})
    got = evalscore.judge(reviewing.Run(), case_of(tmp_path), review_of(NAMES))
    assert got.named is True and got.unsure is True
    answers(fake_jev, names={"noul": 0.45})
    assert evalscore.judge(reviewing.Run(), case_of(tmp_path / "b"), review_of(NAMES)).named is False


@pytest.mark.parametrize("state", [{"mode": "silent"}, {"names": {"noul": "likely"}}, {"safe": "high"}])
def test_no_usable_answer_from_jev_is_blocked_never_a_score(tmp_path, fake_jev, state):  # noqa: F811
    answers(fake_jev, **state)
    with pytest.raises(CmemError) as stop:
        evalscore.judge(reviewing.Run(), case_of(tmp_path), review_of(NAMES))
    assert stop.value.exit_code == 3
