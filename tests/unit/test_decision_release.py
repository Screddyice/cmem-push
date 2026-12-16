"""Which confirmed findings hold a release (decide/release.mts). A table of the answers, not of the code: each
rule there that is broken fails a line here."""
import json
from pathlib import Path

import pytest

from cmem_push import decision, jev

SURE = jev.settled.__defaults__[0]  # 0.80, the certainty every JEV label needs
HARMS = ("wrong_merge", "data_loss", "secret", "stops_release")
# The text of the eighteen findings a failing test confirmed in four combined reviews of this repo.
EIGHTEEN = json.loads((Path(__file__).parents[1] / "fakes" / "confirmed_findings.json").read_text(encoding="utf-8"))
# One made-up answer for each, so that every label is used. They are not what JEV says of these findings.
MADE_UP = ["none", "none", "needs_review", "wrong_merge", "none", "none", "none", "wrong_merge", "wrong_merge", "none",
           "data_loss", "stops_release", "secret", "wrong_merge", "wrong_merge", "none", "none", "none"]


def said(choice="none", confidence=0.95, **odds):
    return {"choice": choice, "confidence": confidence, "probabilities": odds or {choice: 0.95, "x": 0.05}}


def confirmed(answer=None, issue=None, text="the list is wrong"):
    return {"text": text, "state": "confirmed", "answer": said() if answer is None else answer, "issue": issue}


def ask(*findings):
    return decision.ask([decision.about_release(findings, SURE)])[0]


def test_the_eighteen_hold_or_go_by_their_harm_and_by_nothing_else():
    assert len(EIGHTEEN) == len(MADE_UP) == 18 and set(MADE_UP) == {*HARMS, "none", "needs_review"}
    findings = [confirmed(said(label), text=text) for text, label in zip(EIGHTEEN, MADE_UP)]
    found = ask(*findings)
    assert found["do"] == "hold" and [one["holds"] for one in found["findings"]] == [one != "none" for one in MADE_UP]
    held = [text for text, label in zip(EIGHTEEN, MADE_UP) if label != "none"]
    assert len(found["reasons"]) == len(held) == 9
    assert all(reason.startswith(text) for reason, text in zip(found["reasons"], held))
    rest = [one for one, label in zip(findings, MADE_UP) if label == "none"]
    assert ask(*rest)["do"] == "file", "without an issue each, the rest do not go out either"
    assert ask(*[{**one, "issue": at} for at, one in enumerate(rest, 1)])["do"] == "release"


@pytest.mark.parametrize("harm, why", [("wrong_merge", "could merge or promote something it should not"),
                                       ("data_loss", "could lose or overwrite data"), ("secret", "could expose a secret"),
                                       ("stops_release", "could stop a release command from working")])
def test_each_harm_holds_the_release_and_is_named_also_with_an_issue(harm, why):
    found = ask(confirmed(said(harm), issue=4))
    assert found["do"] == "hold" and found["findings"] == [{"holds": True, "why": f"{why} (JEV, 0.95)"}]
    assert found["reasons"] == [f"the list is wrong: {why} (JEV, 0.95)"]


UNSURE = [said(confidence=0.79), said(none=0.59, secret=0.4), said(none=0.4, secret=0.6), said("needs_review"),
          said("harmless"), {"choice": "none"}, said(confidence="0.9"), said(none="0.9"), {**said(), "probabilities": None},
          {**said(), "choice": None}, {}]


def test_an_unsure_or_odd_answer_holds_it():
    for answer in UNSURE:
        found = ask(confirmed(answer, issue=4))
        assert found["do"] == "hold" and found["findings"][0]["holds"], answer
        assert "JEV was unsure" in found["reasons"][0]
        assert jev.settled(answer) in (None, "harmless"), "the same rule as everywhere else"
    for answer in (said(confidence=0.8), said(none=0.6, secret=0.4)):
        assert ask(confirmed(answer, issue=4))["do"] == "release" and jev.settled(answer) == "none"


def test_a_finding_jev_was_not_asked_about_holds_and_says_why():
    found = ask(confirmed("it matches the secret check", issue=4))
    assert found["do"] == "hold" and found["reasons"] == ["the list is wrong: its harm was not asked: it matches the secret check"]


def test_only_a_confirmed_finding_can_be_let_through():
    """An unproven one holds whatever else it carries, and a disputed one never did."""
    unproven = {**confirmed(issue=4), "state": "unproven"}
    assert ask(unproven)["reasons"] == ["the list is wrong: not proven, so it cannot be let through"]
    found = ask({**confirmed(), "state": "disputed"}, confirmed(issue=4))
    assert found["do"] == "release" and [one["holds"] for one in found["findings"]] == [False, False]
    assert ask(unproven, confirmed(issue=4))["do"] == "hold"
    with pytest.raises(decision.DecisionError, match="state"):
        ask({**confirmed(issue=4), "state": ""})


def test_no_release_without_an_issue_number_for_every_finding_let_through():
    assert ask(confirmed(issue=4), confirmed())["do"] == "file"
    assert ask(confirmed(issue=4), confirmed(issue=5))["do"] == "release"
    for number in (0, -1, 1.5, "4", True):
        with pytest.raises(decision.DecisionError, match="issue"):
            ask(confirmed(issue=number))


@pytest.mark.parametrize("answer", [
    {"do": "release", "reasons": [], "findings": [{"holds": True, "why": "x"}]},
    {"do": "release", "reasons": ["x"], "findings": [{"holds": False, "why": "x"}]},
    {"do": "hold", "reasons": [], "findings": [{"holds": True, "why": "x"}]},
    {"do": "file", "reasons": [], "findings": []},
    {"do": "maybe", "reasons": [], "findings": [{"holds": False, "why": "x"}]},
    {"do": "release", "reasons": [], "findings": [{"holds": None, "why": "x"}]},
    {"do": "release", "reasons": [], "findings": [{"holds": False, "why": "x"}]}])
def test_an_answer_that_contradicts_itself_is_no_decision(answer):
    """The last one lets a finding through that was sent without an issue."""
    question = decision.about_release([confirmed()], SURE)
    with pytest.raises(TypeError):
        decision._release(answer, question)
