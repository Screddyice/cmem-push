"""What a reviewer's opinion and JEV's answer to it come to. A table of the answers, not of the code: each rule
of decide/triage.mts that is broken fails a line here."""
import json

import pytest

from cmem_push import config, decision
from cmem_push.jev import settled
from cmem_push.reviewing import Finding

VERDICTS = config.DEFAULT_VERDICTS
BLOCKING, MINOR, BARE = Finding("blocking", "the token is logged"), Finding("minor", "a typo"), Finding("minor", "odd", True)


def jev(choice="MERGE", confidence=0.9, **odds):
    return {"choice": choice, "confidence": confidence, "probabilities": odds or {choice: 0.9, "x": 0.1}}


def said(verdict="MERGE", answer=None, *findings, reviewer="codex"):
    return {"reviewer": reviewer, "verdict": verdict, "reason": "because.", "findings": findings, "answer": answer or jev(verdict)}


def about(*opinions, reviewers="left", rounds=3, threshold=0.8, verdicts=VERDICTS):
    return decision.about_triage(verdicts, threshold, rounds, opinions, reviewers)


def ask(*opinions, **over):
    return decision.ask([about(*opinions, **over)])[0]


def test_jev_agreeing_settles_it_with_the_repos_own_next_step():
    merge, rework, stop = decision.ask([
        about(said()), about(said("REWORK", None, BLOCKING, MINOR, BARE)),
        about(said("STOP", None, BLOCKING), verdicts={"STOP": {"means": "", "next": "block"}})])
    assert merge["do"] == "settle" and merge["verdict"] == {
        "name": "MERGE", "next": "land", "confidence": 0.9, "reason": "because.", "gaps": []}
    assert rework["verdict"]["next"] == "finish", "only a landing verdict has no gaps; any other keeps every finding"
    assert rework["verdict"]["gaps"] == ["the token is logged", "a typo", "odd"] and rework["opinions"][0]["minor"] == []
    assert (stop["do"], stop["verdict"]["next"]) == ("settle", "block")


@pytest.mark.parametrize("findings, but, minor", [
    ((), None, []), ((MINOR,), None, ["a typo"]),
    ((BLOCKING,), "MERGE lands it, with 1 thing that must change first", []),
    ((BARE,), "MERGE lands it, with 1 thing that must change first", []),
    ((BLOCKING, MINOR, BARE), "MERGE lands it, with 2 things that must change first", ["a typo"]),
])
def test_a_landing_verdict_with_something_left_to_change_settles_nothing(findings, but, minor):
    found = ask(said("MERGE", None, *findings))
    assert found["do"] == ("ask" if but else "settle")
    assert (found["opinions"][0]["but"], found["opinions"][0]["minor"]) == (but, minor)
    ended = ask(said("MERGE", None, *findings), rounds=1)
    assert ended["do"] == ("block" if but else "settle")
    assert not but or ended["reason"] == f"codex said MERGE and JEV said MERGE ({but})"


SURE = [jev(), jev(confidence=0.8), jev(MERGE=0.6, HOLD=0.4), jev(MERGE=1.0), jev(MERGE=0.5, HOLD=0.3, REWORK=0.2)]
UNSURE = [jev(confidence=0.79), jev(MERGE=0.59, HOLD=0.4), jev(MERGE=0.3, HOLD=0.7), jev(MERGE=0.5, HOLD=0.5)]
ODD = [{"choice": "MERGE"}, {**jev(), "choice": None}, {**jev(), "choice": 7}, {**jev(), "confidence": None},
       {**jev(), "confidence": "0.9"}, {**jev(), "confidence": True}, {**jev(), "probabilities": {}}, {**jev(), "probabilities": None},
       {**jev(), "probabilities": [0.9]}, jev(MERGE="0.9"), jev(MERGE=0.9, HOLD="0.8"), jev("GHOST"), jev("needs_review")]


def test_jev_names_a_verdict_only_when_it_is_sure():
    found = decision.ask([about(said("MERGE", answer)) for answer in (*SURE, *UNSURE, *ODD)])
    assert [one["do"] for one in found] == ["settle"] * len(SURE) + ["ask"] * len(UNSURE + ODD)
    assert [one["opinions"][0]["sure"] for one in found] == [True] * len(SURE) + [False] * len(UNSURE + ODD)
    assert ask(said(answer=jev(confidence=0.6)), threshold=0.6)["do"] == "settle", "the threshold is the repo's"
    own = {**VERDICTS, "needs_review": {"means": "", "next": "land"}}
    assert ask(said("needs_review"), verdicts=own)["do"] == "ask", "also when the repo has a verdict of that name"


def test_triage_and_routing_agree_on_when_jev_is_sure():
    """routing reads JEV through jev.settled and triage through decide/triage.mts. One rule, so one answer."""
    answers = [jev(choice, sure, MERGE=one, HOLD=two) for choice in ("MERGE", "HOLD", "needs_review")
               for sure in (0, 0.79, 0.8, 0.81, 1) for one in (0.1, 0.3, 0.5, 0.6, 0.8, 1.0) for two in (0, 0.2, 0.3, 0.4, 0.6)]
    answers += [answer for answer in (*SURE, *UNSURE, *ODD) if answer["choice"] != "GHOST"]  # each has its own list of names
    found = decision.ask([about(said("MERGE", answer)) for answer in answers])
    heard = [one["opinions"][0]["jev"] if one["opinions"][0]["sure"] else None for one in found]
    assert heard == [settled(answer, 0.8) for answer in answers] and {"MERGE", "HOLD", None} == set(heard)


def test_jev_naming_another_verdict_settles_nothing():
    found = ask(said("MERGE", jev("HOLD")))
    assert found["do"] == "ask" and found["opinions"][0] == {
        "jev": "HOLD", "sure": True, "confidence": 0.9, "but": None, "minor": []}


def test_when_the_next_reviewer_is_asked_and_how_it_ends():
    one, two = said("MERGE", jev("HOLD")), said("HOLD", jev(confidence=0.55, choice="HOLD"), reviewer="devin")
    told = "codex said MERGE and JEV said HOLD"
    both = f"{told}; devin said HOLD and JEV was unsure (HOLD at 0.55)"
    cases = [((), "left", 3, None), ((one,), "left", 2, None), ((one, two), "left", 2, both), ((one, two), "none left", 2, both),
             ((one,), "none left", 2, f"{told}; no other reviewer to ask"), ((), "none left", 3, "no other reviewer to ask"),
             ((one, two), "none answered", 3, f"{both}; no other reviewer answered")]
    for (opinions, left, rounds, reason), found in zip(cases, decision.ask(
            [about(*case[0], reviewers=case[1], rounds=case[2]) for case in cases])):
        assert (found["do"], found.get("reason")) == ("block" if reason else "ask", reason), (left, rounds)
    assert ask(one, said("HOLD", reviewer="devin"), reviewers="none left", rounds=2)["verdict"]["name"] == "HOLD"


@pytest.mark.parametrize("change, why", [
    ({"verdict": "SHIP"}, r"opinions\[0\].verdict is not a verdict of this repo"), ({"reason": None}, "reason is not text"),
    ({"answer": None}, "answer is not an object"), ({"findings": [Finding("major", "x")]}, "label is not one of blocking"),
])
def test_an_opinion_in_another_shape_is_no_decision(change, why):
    with pytest.raises(decision.DecisionError, match=why):
        ask({**said(), **change})


def test_a_next_step_or_a_state_this_tool_does_not_know_is_no_decision():
    with pytest.raises(decision.DecisionError, match="next is not one of land"):
        ask(verdicts={"MERGE": {"means": "", "next": "merge"}})
    with pytest.raises(decision.DecisionError, match="reviewers is not one of left"):
        ask(reviewers="some")


HEARD = {"jev": "MERGE", "sure": True, "confidence": 0.9, "but": None, "minor": []}
LANDS = {"name": "MERGE", "next": "land", "confidence": 0.9, "reason": "fine."}


@pytest.mark.parametrize("answer", [
    {}, {"outcome": {"do": "land"}, "opinions": [HEARD]}, {"outcome": {"do": "ask"}, "opinions": []},
    {"outcome": {"do": "ask"}, "opinions": [{**HEARD, "sure": 1}]}, {"outcome": {"do": "ask"}, "opinions": [{**HEARD, "confidence": True}]},
    {"outcome": {"do": "block", "reasons": []}, "opinions": [HEARD]}, {"outcome": {"do": "block"}, "opinions": [HEARD]},
    *({"outcome": {"do": "settle", "verdict": verdict}, "opinions": [HEARD]} for verdict in (
        None, {**LANDS, "gaps": ["the token is logged"]}, {**LANDS, "name": "SHIP"}, {**LANDS, "next": "close"},
        {**LANDS, "confidence": "high"}, {**LANDS, "reason": None})),
])
def test_an_answer_about_triage_in_another_shape_is_no_decision(tmp_path, monkeypatch, answer):
    node = tmp_path / "node"
    node.write_text("#!/bin/sh\n[ \"$1\" = --version ] && echo v24.1.0 && exit 0\nread -r line\ncat <<'END'\n"
                    + json.dumps({"answers": [answer]}) + "\nEND\n")
    node.chmod(0o755)
    monkeypatch.setenv("CMEM_PUSH_NODE", str(node))
    with pytest.raises(decision.DecisionError, match="nothing was decided"), decision.conversation() as talk:
        talk([about(said())])


def test_a_conversation_goes_on_after_an_answer_and_ends_at_the_first_wrong_question():
    with decision.conversation() as talk:
        assert talk([about()])[0]["do"] == "ask" and talk([about(said())])[0]["do"] == "settle"
        with pytest.raises(decision.DecisionError, match="ask is not land"):
            talk([{"ask": "merge"}])
        with pytest.raises(decision.DecisionError):
            talk([about()])
