"""Python's side of the decision: no answer, or one in another shape, is never a yes."""
import json
import os
import re
from pathlib import Path

import pytest

from cmem_push import decision
from cmem_push.commands import doctor

SHA = "a1b2c3d4" + "0" * 32
CHECKS = decision.about_checks(SHA, [{"name": "e2e", "status": "completed", "conclusion": "success"}], [])
YES = {"failing": [], "waiting": [], "decision": {"may": True}}


@pytest.fixture
def fake_node(tmp_path, monkeypatch):
    def make(script):
        path = tmp_path / "node"
        path.write_text(f"#!/bin/sh\ncat > /dev/null\n{script}\n")
        path.chmod(0o755)
        monkeypatch.setenv("CMEM_PUSH_NODE", str(path))
    return make


def test_no_questions_start_nothing(monkeypatch):
    monkeypatch.setenv("CMEM_PUSH_NODE", "/nowhere/node")
    assert decision.ask([]) == []


def test_without_node_nothing_is_decided(monkeypatch):
    monkeypatch.setenv("CMEM_PUSH_NODE", "/nowhere/node")
    with pytest.raises(decision.DecisionError, match="Node was not found.*22.18.*CMEM_PUSH_NODE") as failed:
        decision.ask([CHECKS])
    assert failed.value.exit_code == 3


def test_a_node_that_is_too_old_is_named_with_what_is_needed(fake_node):
    fake_node('[ "$1" = --version ] && echo v20.19.4 && exit 0\necho "Unknown file extension .mts" >&2; exit 1')
    with pytest.raises(decision.DecisionError, match="it is v20.19.4, and this needs Node 22.18"):
        decision.ask([CHECKS])
    found = doctor._node()
    assert not found["ok"] and not found["required"] and "v20.19.4 is too old" in found["detail"]


@pytest.mark.parametrize("version, ok", [("v20.19.4", False), ("v22.17.1", False), ("v22.18.0", True), ("v23.5.0", False),
                                         ("v23.6.0", True), ("v24.0.0", True), ("v26.13.1", True), ("", False), ("24", False)])
def test_which_node_runs_typescript_without_a_flag(version, ok):
    assert decision.usable(version) is ok


def test_a_node_that_hangs_is_stopped_and_decides_nothing(fake_node, monkeypatch):
    fake_node("sleep 30")
    monkeypatch.setattr(decision, "TIMEOUT", 0.3)
    with pytest.raises(decision.DecisionError, match="timed out"):
        decision.ask([CHECKS])


@pytest.mark.parametrize("answers", [
    [], [YES, YES], None, {"0": YES}, [None], [{}],
    [{**YES, "decision": {}}], [{**YES, "decision": {"may": 1}}], [{**YES, "decision": {"may": "true"}}],
    [{**YES, "decision": {"may": False}}], [{**YES, "decision": {"may": False, "reasons": []}}],
    [{**YES, "decision": {"may": True, "reasons": ["checks failing: e2e"]}}],
    [{**YES, "decision": {"may": False, "reasons": "no"}}], [{**YES, "failing": None}], [{"decision": {"may": True}}],
])
def test_an_answer_in_another_shape_is_no_decision(fake_node, answers):
    fake_node(f"[ \"$1\" = --version ] && echo v24.1.0 && exit 0\ncat <<'END'\n{json.dumps({'answers': answers})}\nEND")
    with pytest.raises(decision.DecisionError, match="nothing was decided"):
        decision.ask([CHECKS])


@pytest.mark.parametrize("script", ["", "echo not json", f"echo '{json.dumps({'answers': [YES]})}'; exit 1"])
def test_a_node_that_says_nothing_or_fails_is_no_decision(fake_node, script):
    fake_node(script)
    with pytest.raises(decision.DecisionError, match="nothing was decided"):
        decision.ask([CHECKS])


def changed(**over):
    return {**CHECKS, "commit": {**CHECKS["commit"], **over}}


STATUS = {"context": "ci/x", "state": "success", "description": "", "creator": "boss", "setter": "unasked"}
PULL = {"draft": "no", "labels": [], "parked": "", "base": "a", "mergeable": "MERGEABLE", "asks": 3, "commit": CHECKS["commit"]}


@pytest.mark.parametrize("question, said", [
    ({"ask": "checks"}, r"questions\[1\].commit is not an object"),
    ({**CHECKS, "ask": "merge"}, "ask is not land, checks, status, triage or release"),
    (changed(sha=""), "sha is not a named commit"), (changed(runs=None), "runs is not a list"),
    (changed(runs=[{"name": "e2e", "status": "completed"}]), r"runs\[0\].conclusion is not text"),
    (changed(statuses=[{**STATUS, "state": None}]), "state is not text"),
    (changed(statuses=[{**STATUS, "setter": True}]), "setter is not one of trusted"),
    ({"ask": "land", "onto": "a", "pull": {**PULL, "draft": False}}, "draft is not no, ours or theirs"),
    ({"ask": "land", "onto": "a", "pull": {**PULL, "commit": None}}, "commit is not an object"),
    ({"ask": "status", "context": "ci/x", "commit": {"sha": SHA, "statuses": [STATUS]}}, "nobody looked up who set ci/x"),
])
def test_facts_in_another_shape_stop_the_whole_batch_and_are_named(question, said):
    with pytest.raises(decision.DecisionError, match=said):
        decision.ask([CHECKS, question])


def test_a_pull_requests_statuses_must_have_been_settled_first():
    """GitHub's own statuses do not say who set them counts. Without that there is no decision, not a yes."""
    raw = {key: value for key, value in {**STATUS, "context": "cmem-push/review"}.items() if key != "setter"}
    facts = {**PULL, **CHECKS["commit"], "draft": False, "ours": False, "statuses": [raw]}
    with pytest.raises(decision.DecisionError, match="setter is not one of trusted"):
        decision.ask([decision.about_pull(facts, "a", 3)])
    facts["statuses"] = decision.settled([raw], lambda login, context: login == "boss", "cmem-push/review",
                                         "cmem-push/preflight")
    assert decision.ask([decision.about_pull(facts, "a", 3)])[0]["reasons"] == []


def test_every_word_github_has_for_a_check_gets_its_reason():
    """A table of the answers, not of the code: a word that turns green by mistake fails here."""
    failing, running, waiting = "checks failing: ci", "checks still running: ci", "checks waiting for a maintainer's approval: ci"
    want = {("completed", word): reason for reason, words in (
        (None, ("success", "neutral", "skipped")), (waiting, ("action_required",)),
        (failing, ("failure", "cancelled", "timed_out", "stale", "startup_failure", "a_new_word", "", None))) for word in words}
    want.update({(word, None): running for word in ("queued", "in_progress", "requested", "pending", "a_new_word")})
    want[("waiting", None)] = waiting
    states = {"success": None, "pending": running, "failure": failing, "error": failing, "a_new_word": failing, "": failing}
    asked = [decision.about_checks(SHA, [{"name": "ci", "status": status, "conclusion": said}], []) for status, said in want]
    asked += [decision.about_checks(SHA, [], [{**STATUS, "context": "ci", "state": state}]) for state in states]
    found = [answer["reasons"] for answer in decision.ask(asked)]
    assert found == [[reason] if reason else [] for reason in (*want.values(), *states.values())]


def test_who_set_a_status_is_asked_only_until_one_counts():
    asked = []

    def trust(login, context):
        asked.append((login, context))
        return login == "boss"

    listed = [{"context": context, "state": "success", "creator": login, "description": ""} for context, login in (
        ("mine", "dev"), ("ci/x", "bot"), ("mine", "boss"), ("mine", "old"))]
    found = decision.settled(listed, trust, "mine")
    assert [status["setter"] for status in found] == ["untrusted", "unasked", "trusted", "unasked"]
    assert asked == [("dev", "mine"), ("boss", "mine")]


def test_the_typescript_has_no_any_and_no_cast_but_as_const():
    files = sorted(decision.PROGRAM.parent.glob("*.mts"))
    assert len(files) == 6
    for path in files:
        code = re.sub(r"/\*.*?\*/|//[^\n]*|\"[^\"\n]*\"|`[^`\n]*`", "", path.read_text(), flags=re.S)
        assert not re.search(r"\bany\b|\bas (?!const\b)|@ts-|[\w)\]]!(?!=)", code), path.name


def test_an_installed_package_holds_the_typescript():
    text = (Path(__file__).resolve().parents[2] / "pyproject.toml").read_text()
    assert '"decide/*.mts"' in text and os.path.isfile(decision.PROGRAM)
