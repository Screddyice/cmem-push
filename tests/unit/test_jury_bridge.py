"""The bridge is run as a script under another interpreter, so these tests run it that way too."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from cmem_push import jury_bridge
from fakes.model_fakes import APPROVE, CHANGES, fake_jury  # noqa: F401

BRIDGE = Path(jury_bridge.__file__)


def bridge(request, module=None):
    module = module or os.environ["CMEM_PUSH_JURY_MODULE"]
    done = subprocess.run([sys.executable, str(BRIDGE), str(module)], input=json.dumps(request),
                          capture_output=True, text=True, timeout=60)
    lines = done.stdout.strip().splitlines()
    return done.returncode, json.loads(lines[-1]) if lines else None, done


ASK = {"op": "ask", "peer": "devin", "author": "claude", "instructions": "Break it.\n", "content": "the diff"}


def test_ask_returns_the_review_with_the_model_and_passes_the_arguments_through(fake_jury):
    fake_jury.set(peers={"devin": CHANGES}, models={"devin": "swe-2-flash-medium"})
    code, answer, _ = bridge(ASK)
    assert code == 0 and answer["ok"] is True
    assert {k: answer[k] for k in ("peer", "model", "verdict", "summary", "findings")} == {
        "peer": "devin", "model": "swe-2-flash-medium", **CHANGES}
    assert answer["seconds"] >= 0
    asked = fake_jury.calls("ask_peer")
    assert len(asked) == 1 and (asked[0]["peer"], asked[0]["use"], asked[0]["author"]) == ("devin", "review", "claude")
    assert (asked[0]["instructions"], asked[0]["content"]) == ("Break it.\n", "the diff")


def test_reviewers_lists_the_chain_the_outages_and_each_model(fake_jury):
    fake_jury.set(chain=["codex", "devin"], models={"devin": "swe-2-flash-medium"}, outages={"codex": 4102444800})
    code, answer, _ = bridge({"op": "reviewers", "author": "claude"})
    assert code == 0 and answer == {"ok": True, "chain": ["codex", "devin"], "outages": {"codex": 4102444800},
                                    "models": {"codex": None, "devin": "swe-2-flash-medium"}}


@pytest.mark.parametrize("state, why", [
    ({"raises": {"chain": "boom"}}, "RuntimeError: boom"),
    ({"raises": {"outages": "boom"}}, "RuntimeError: boom"),
    ({"raises": {"model_for": "boom"}}, "RuntimeError: boom"),
    ({"outages_shape": 7}, "outages"),
    ({"outages_shape": ["codex"]}, "outages"),
    ({"chain": ["codex", 7]}, "chain"),            # a name that is not text is not dropped quietly
    ({"chain": "codex"}, "chain"),
    ({"chain": None}, "chain"),
    ({"models": {"codex": ["gpt-x"]}}, "model_for"),
])
def test_a_jury_that_fails_while_listing_reviewers_is_exit_3_with_one_json_answer(fake_jury, state, why):
    fake_jury.set(**{"chain": ["codex", "devin"], **state})
    code, answer, done = bridge({"op": "reviewers", "author": "claude"})
    assert code == 3 and answer["ok"] is False and why in answer["error"] and "Traceback" not in done.stderr
    assert len(done.stdout.strip().splitlines()) == 1


@pytest.mark.parametrize("state", [
    {"raises": {"model_for": "boom"}}, {"raises": {"outages": "boom"}}, {"outages_shape": 7},
    {"outages_shape": ["devin"]}, {"models": {"devin": {"name": "swe"}}},
])
def test_a_jury_fault_before_the_ask_is_no_answer_from_that_reviewer_and_nobody_is_asked(fake_jury, state):
    fake_jury.set(peers={"devin": APPROVE}, **state)
    code, answer, done = bridge(ASK)
    assert code == 0 and answer["ok"] is False and answer["kind"] == "no_answer" and answer["peer"] == "devin"
    assert answer["reason"].startswith("the jury raised ") and "Traceback" not in done.stderr
    assert fake_jury.calls("ask_peer") == []  # an outage list that cannot be read asks nobody


@pytest.mark.parametrize("name", ["ask_peer", "chain", "model_for", "outages"])
def test_a_jury_without_one_of_the_four_names_is_exit_3_before_anything_is_asked(fake_jury, name):
    fake_jury.set(peers={"devin": APPROVE}, missing=[name])
    code, answer, done = bridge(ASK)
    assert code == 3 and answer["ok"] is False and name in answer["error"] and name in done.stderr
    assert fake_jury.calls("ask_peer") == []


def test_a_jury_that_cannot_be_imported_or_found_is_exit_3(fake_jury, tmp_path):
    fake_jury.set(import_error="No module named 'llmjury'")
    code, answer, _ = bridge(ASK)
    assert code == 3 and "No module named 'llmjury'" in answer["error"]
    code, answer, _ = bridge(ASK, module=tmp_path / "gone.py")
    assert code == 3 and "gone.py" in answer["error"]
    (tmp_path / "exits.py").write_text("import sys\nsys.exit(5)\n")  # a module that exits when loaded
    code, answer, _ = bridge(ASK, module=tmp_path / "exits.py")
    assert code == 3 and "SystemExit: 5" in answer["error"]


def test_a_reviewer_in_an_outage_is_not_asked(fake_jury):
    fake_jury.set(peers={"devin": APPROVE}, outages={"devin": 4102444800})
    code, answer, _ = bridge(ASK)
    assert code == 0 and answer["ok"] is False and answer["kind"] == "outage" and "outage" in answer["reason"]
    assert fake_jury.calls("ask_peer") == []


@pytest.mark.parametrize("state", [{"raises": {"model_for": "boom"}}, {"models": {"devin": 7}}])
def test_an_outage_is_an_outage_even_when_the_model_cannot_be_read(fake_jury, state):
    fake_jury.set(peers={"devin": APPROVE}, outages={"devin": 4102444800}, **state)
    code, answer, _ = bridge(ASK)
    assert code == 0 and answer["ok"] is False and answer["kind"] == "outage" and answer["model"] is None
    assert fake_jury.calls("ask_peer") == []


def test_no_answer_carries_the_jurys_reason(fake_jury):
    fake_jury.set(peers={"devin": {"fail": "usage limit, resets 5pm"}})
    code, answer, _ = bridge(ASK)
    assert code == 0 and answer["ok"] is False and answer["kind"] == "no_answer"
    assert answer["reason"] == "usage limit, resets 5pm" and answer["peer"] == "devin"


def test_a_reason_the_jury_put_in_a_new_failure_note_is_still_read(fake_jury):
    fake_jury.set(peers={"devin": {"fail": "usage limit, resets 5pm", "rebind": True}}, stale_failure="old reason")
    code, answer, _ = bridge(ASK)
    assert code == 0 and answer["kind"] == "no_answer" and answer["reason"] == "usage limit, resets 5pm"


def test_a_jury_that_exits_while_asking_is_no_answer_with_one_json_line(fake_jury):
    fake_jury.set(peers={"devin": {"exit": 7}})
    code, answer, done = bridge(ASK)
    assert code == 0 and answer["ok"] is False and answer["kind"] == "no_answer"
    assert answer["reason"] == "the jury raised SystemExit: 7" and len(done.stdout.strip().splitlines()) == 1


def test_a_jury_that_exits_while_listing_is_exit_3_with_one_json_line(fake_jury):
    fake_jury.set(chain=["codex"], raises={"chain": "exit"})
    code, answer, done = bridge({"op": "reviewers", "author": "claude"})
    assert code == 3 and answer["ok"] is False and "SystemExit" in answer["error"]
    assert len(done.stdout.strip().splitlines()) == 1


def test_no_answer_without_a_reason_says_so(fake_jury):
    fake_jury.set(peers={"devin": {"none": True}})
    _, answer, _ = bridge(ASK)
    assert answer["ok"] is False and answer["kind"] == "no_answer" and answer["reason"] == ""
    fake_jury.set(peers={"devin": {"none": True}}, stale_failure="usage limit")  # not written by this call
    assert bridge(ASK)[1]["reason"] == ""
    fake_jury.set(peers={"devin": {"none": True}}, missing=["FAILURE"])  # the reason is optional, the four names are not
    code, answer, _ = bridge(ASK)
    assert code == 0 and answer["ok"] is False and answer["reason"] == ""


def test_a_fault_inside_the_jury_is_no_answer_from_that_reviewer(fake_jury):
    fake_jury.set(peers={"devin": {"raise": "boom"}})
    code, answer, _ = bridge(ASK)
    assert code == 0 and answer["ok"] is False and answer["kind"] == "no_answer"
    assert answer["reason"] == "the jury raised RuntimeError: boom"


@pytest.mark.parametrize("shape", [
    "approve", {"verdict": "approve"}, {"verdict": "lgtm", "summary": "", "findings": []},
    {"verdict": "approve", "summary": "fine", "findings": "none"},
    {"verdict": "changes_requested", "summary": "bad", "findings": "none"},
    {"verdict": "approve", "summary": "fine", "findings": [1, 2]},
    {"verdict": "approve", "summary": "fine", "findings": ["[minor] x"]},          # an approval with a finding
    {"verdict": "changes_requested", "summary": "bad", "findings": []},            # a rejection with none
    {"verdict": "changes_requested", "summary": "bad", "findings": [""]},          # a finding that says nothing
    {"verdict": "changes_requested", "summary": "bad", "findings": ["[minor] x", "  \n"]},
])
def test_an_answer_in_another_shape_is_a_failure_not_a_review(fake_jury, shape):
    fake_jury.set(peers={"devin": {"shape": shape}})
    code, answer, _ = bridge(ASK)
    assert code == 0 and answer["ok"] is False and answer["kind"] == "bad_answer"


def test_what_the_jury_prints_never_reaches_the_answer(fake_jury):
    fake_jury.set(peers={"devin": {**APPROVE, "print": '{"ok": true, "verdict": "approve"}'}})
    code, answer, done = bridge(ASK)
    assert code == 0 and len(done.stdout.strip().splitlines()) == 1 and answer["peer"] == "devin"
    assert done.stderr.count('"verdict": "approve"') == 2


@pytest.mark.parametrize("request_text", ["", "not json", "[]", '{"op": "dance"}', '{"op": "ask", "peer": "devin"}'])
def test_a_bad_request_is_exit_2(fake_jury, request_text):
    done = subprocess.run([sys.executable, str(BRIDGE), os.environ["CMEM_PUSH_JURY_MODULE"]], input=request_text,
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 2 and json.loads(done.stdout)["ok"] is False


def test_the_module_path_is_required(fake_jury):
    done = subprocess.run([sys.executable, str(BRIDGE)], input=json.dumps(ASK), capture_output=True, text=True)
    assert done.returncode == 2


def run_timeouts(fake_jury):
    return [call["timeout"] for call in fake_jury.calls("run")]


def test_the_callers_limit_replaces_the_jurys_shorter_model_call_limits_and_nothing_else(fake_jury):
    fake_jury.set(peers={"devin": {**APPROVE, "runs": [None, 70, 150, 5, 20, 240]}})
    code, answer, _ = bridge({**ASK, "limit": 200})
    assert code == 0 and answer["ok"] is True and answer["time_limit"] == "caller"
    assert run_timeouts(fake_jury) == [200, 200, 200, 5, 20, 240]  # git helpers keep theirs; a longer limit is never lowered


def test_a_limit_shorter_than_the_jurys_leaves_the_jurys(fake_jury):
    fake_jury.set(peers={"devin": {**APPROVE, "runs": [None, 150]}})
    code, answer, _ = bridge({**ASK, "limit": 30})
    assert code == 0 and answer["ok"] is True and run_timeouts(fake_jury) == [70, 150]
    assert answer["time_limit"] == "caller", "the run was wrapped; the caller ends the process at its own limit"


def test_a_jury_without_run_keeps_its_own_limits_and_says_so(fake_jury):
    fake_jury.set(peers={"devin": APPROVE}, missing=["run"])
    code, answer, _ = bridge({**ASK, "limit": 200})
    assert code == 0 and answer["ok"] is True and answer["time_limit"] == "jury"


def test_without_a_limit_the_jurys_limits_apply(fake_jury):
    fake_jury.set(peers={"devin": {**APPROVE, "runs": [None, 150]}})
    code, answer, _ = bridge(ASK)
    assert code == 0 and answer["time_limit"] == "jury" and run_timeouts(fake_jury) == [70, 150]


@pytest.mark.parametrize("limit", ["200", True, None, [200], 0, -5, float("inf")])
def test_a_bad_limit_is_a_bad_request(fake_jury, limit):
    fake_jury.set(peers={"devin": APPROVE})
    code, answer, _ = bridge({**ASK, "limit": limit})
    assert code == 2 and answer["ok"] is False and "limit" in answer["error"]
    assert fake_jury.calls("ask_peer") == []
