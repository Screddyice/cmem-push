import json
import sys
import time

import pytest

from cmem_push import CmemError, jury
from fakes.model_fakes import APPROVE, CHANGES, fake_jury  # noqa: F401

FOUR = ["codex", "cursor", "devin", "grok"]
DOWN = {"ok": False, "kind": "auth", "reason": "401"}


def test_reviewers_keeps_the_jurys_order(fake_jury):
    fake_jury.set(chain=FOUR)
    assert jury.reviewers("claude", jury.Run()) == FOUR
    assert fake_jury.calls("chain")[0]["author"] == "claude"


def test_reviewers_never_include_the_author_or_its_model_family(fake_jury):
    fake_jury.set(chain=["claude", "codex", "cursor", "devin"],
                  models={"cursor": "claude-opus-5-5-high", "devin": "swe-2-flash-medium"})
    run = jury.Run()
    assert jury.reviewers("claude", run) == ["codex", "devin"]
    fake_jury.set(chain=["claude", "codex", "cursor"], models={"cursor": "gpt-5.3-codex-high"})
    assert jury.reviewers("codex", run) == ["claude"] and run.notes == []
    assert jury.reviewers("cursor", run) == ["claude", "codex"]  # cursor has no family of its own, and is still left out
    assert run.notes == ["the author cursor has no known model family, so only cursor itself was left out"]
    jury.reviewers("cursor", run)
    assert len(run.notes) == 1  # said once a run


def test_the_run_is_not_optional_so_no_skip_or_timeout_is_recorded_nowhere(fake_jury):
    fake_jury.set(chain=FOUR, peers={"devin": APPROVE})
    with pytest.raises(TypeError):
        jury.reviewers("claude")
    with pytest.raises(TypeError):
        jury.ask("devin", "i", "c", "claude")
    assert fake_jury.calls() == []


def test_a_reviewer_in_an_outage_is_skipped_with_the_reason(fake_jury):
    fake_jury.set(chain=FOUR, outages={"codex": 4102444800})
    run = jury.Run()
    assert jury.reviewers("claude", run) == ["cursor", "devin", "grok"]
    assert run.skipped == {"codex": "the jury lists it as in an outage"}


def test_a_provider_the_router_marks_all_unavailable_is_skipped(fake_jury):
    now = time.time()
    fake_jury.set(chain=FOUR)
    fake_jury.availability({
        "codex": {"gpt-a": {**DOWN, "checked": now - 60}, "gpt-b": {**DOWN, "checked": now - 90}},
        "cursor": {"composer": {"ok": True, "checked": now}, "opus": {**DOWN, "checked": now}},   # one still serves
        "devin": {"swe": {**DOWN, "checked": now - 25 * 3600}},                                      # too old to trust
        "grok": {"grok-4": {"ok": False, "kind": "rate_limit", "reason": "429", "checked": now}},   # passes in minutes
    })
    run = jury.Run()
    assert jury.reviewers("claude", run) == ["cursor", "devin", "grok"]
    assert run.skipped == {"codex": "the router marks every codex model unavailable (401)"}
    assert run.notes == []


@pytest.mark.parametrize("content", ["not json", "[]", '{"codex": "down"}', '{"codex": {}}', '{"codex": {"m": 1}}'])
def test_an_availability_file_that_cannot_be_read_skips_nobody_and_is_noted(fake_jury, content):
    fake_jury.set(chain=FOUR)
    fake_jury.availability(content)
    run = jury.Run()
    assert jury.reviewers("claude", run) == FOUR and run.skipped == {}
    assert len(run.notes) == (0 if content == '{"codex": {}}' else 1)


def test_one_unreadable_provider_in_the_availability_file_does_not_hide_the_others(fake_jury):
    fake_jury.set(chain=FOUR)
    fake_jury.availability({"cursor": "down", "codex": {"gpt-a": {**DOWN, "checked": time.time()}}, "grok": {"m": 1}})
    run = jury.Run()
    assert jury.reviewers("claude", run) == ["cursor", "devin", "grok"]
    assert run.skipped == {"codex": "the router marks every codex model unavailable (401)"}
    assert len(run.notes) == 2 and "cursor" in run.notes[0] and "grok" in run.notes[1]


def test_no_availability_file_skips_nobody(fake_jury):
    fake_jury.set(chain=FOUR)
    run = jury.Run()
    assert jury.reviewers("claude", run) == FOUR and run.skipped == {} and run.notes == []


def test_a_reviewer_skipped_earlier_in_the_run_is_left_out(fake_jury):
    fake_jury.set(chain=FOUR)
    run = jury.Run()
    run.skip("devin", "not signed in")
    run.skip("devin", "a later reason does not replace the first")
    assert jury.reviewers("claude", run) == ["codex", "cursor", "grok"]
    assert run.skipped == {"devin": "not signed in"}


def test_ask_returns_the_answer(fake_jury):
    fake_jury.set(peers={"devin": CHANGES}, models={"devin": "swe-2-flash-medium"})
    answer = jury.ask("devin", "Break it.\n", "the diff", "claude", jury.Run())
    assert isinstance(answer, jury.Answer)
    assert (answer.peer, answer.model, answer.verdict, answer.summary) == (
        "devin", "swe-2-flash-medium", "changes_requested", "One hole.")
    assert answer.findings == CHANGES["findings"] and answer.seconds >= 0
    asked = fake_jury.calls("ask_peer")[0]
    assert (asked["instructions"], asked["content"], asked["author"]) == ("Break it.\n", "the diff", "claude")


@pytest.mark.parametrize("reason", [
    "usage limit, resets 5pm", "not signed in", "You have hit your quota for this month",
    "Error: 401 Unauthorized", "Your credit balance is too low", "Please log in again", "not installed",
    "not included in your weekly usage", "invalid API key", "out of credits",
])
def test_an_auth_credit_quota_or_usage_error_is_a_skip(fake_jury, reason):
    fake_jury.set(peers={"devin": {"fail": reason}})
    failure = jury.ask("devin", "i", "c", "claude", jury.Run())
    assert isinstance(failure, jury.Failure) and (failure.kind, failure.reason) == ("skipped", reason)


@pytest.mark.parametrize("reason", [
    "API Error: 402", "HTTP 403", "status code 401", "403 Forbidden", "billing hard limit has been reached",
    "Billing error: card declined", 'API Error: {"type": "authentication_error"}', "401", " 402. ", "quota_exceeded",
])
def test_an_error_code_or_a_billing_error_is_a_skip(fake_jury, reason):
    fake_jury.set(peers={"devin": {"fail": reason}})
    assert jury.ask("devin", "i", "c", "claude", jury.Run()).kind == "skipped"


@pytest.mark.parametrize("reason", [
    'File "billing.py", line 401, in charge', "the diff renames billing_total to invoice_total",
    "wrote 403 bytes and stopped", "KeyError: 402", "SyntaxError: missing closing quotation mark",
])
def test_a_number_or_the_word_billing_in_passing_does_not_skip_a_healthy_reviewer(fake_jury, reason):
    fake_jury.set(peers={"devin": {"fail": reason}})
    run = jury.Run()
    assert jury.ask("devin", "i", "c", "claude", run).kind == "failed" and run.skipped == {}


def test_a_reviewer_the_jury_lists_as_out_is_a_skip(fake_jury):
    fake_jury.set(peers={"devin": APPROVE}, outages={"devin": 4102444800})
    failure = jury.ask("devin", "i", "c", "claude", jury.Run())
    assert (failure.kind, failure.reason) == ("skipped", "the jury lists it as in an outage")


def test_a_timeout_inside_the_jury_is_timed_out_not_skipped(fake_jury):
    fake_jury.set(peers={"devin": {"fail": "timed out after 150s"}})
    assert jury.ask("devin", "i", "c", "claude", jury.Run()).kind == "timed_out"


@pytest.mark.parametrize("reason", ["timed out after 403 seconds", "timed out; the usage limit may be near"])
def test_a_timeout_that_also_names_a_code_or_a_limit_is_still_a_timeout(fake_jury, reason):
    fake_jury.set(peers={"devin": {"fail": reason}})
    assert jury.ask("devin", "i", "c", "claude", jury.Run()).kind == "timed_out"  # a skip would take it out for the whole run


def test_ask_with_a_run_records_the_skip_and_never_asks_that_reviewer_again(fake_jury):
    fake_jury.set(peers={"devin": {"fail": "usage limit, resets 5pm"}})
    run = jury.Run()
    first = jury.ask("devin", "i", "c", "claude", run)
    assert first.kind == "skipped" and run.skipped == {"devin": "usage limit, resets 5pm"}
    fake_jury.set(peers={"devin": APPROVE})  # even an answer now would come from a model the run gave up on
    again = jury.ask("devin", "i", "c", "claude", run)
    assert isinstance(again, jury.Failure) and (again.kind, again.reason, again.seconds) == (
        "skipped", "usage limit, resets 5pm", 0.0)
    assert len(fake_jury.calls("ask_peer")) == 1 and run.timed_out == []


def test_ask_with_a_run_records_each_timeout_and_may_ask_again(fake_jury):
    fake_jury.set(peers={"devin": {"fail": "timed out after 150s"}, "codex": {"sleep": 30}})
    run = jury.Run()
    assert jury.ask("devin", "i", "c", "claude", run).kind == "timed_out"
    assert jury.ask("devin", "i", "c", "claude", run).kind == "timed_out"
    assert jury.ask("codex", "i", "c", "claude", run, timeout=0.5).kind == "timed_out"
    assert run.timed_out == ["devin", "devin", "codex"] and run.skipped == {}
    assert len(fake_jury.calls("ask_peer")) == 3


def test_ask_with_a_run_leaves_it_alone_on_an_answer_or_a_plain_failure(fake_jury):
    fake_jury.set(peers={"devin": APPROVE, "codex": {"fail": "reply was not a valid review"}})
    run = jury.Run()
    assert isinstance(jury.ask("devin", "i", "c", "claude", run), jury.Answer)
    assert jury.ask("codex", "i", "c", "claude", run).kind == "failed"
    assert (run.skipped, run.timed_out, run.notes) == ({}, [], [])


def test_a_reviewer_over_the_limit_is_stopped_and_timed_out(fake_jury):
    fake_jury.set(peers={"devin": {"sleep": 30}})
    started = time.monotonic()
    failure = jury.ask("devin", "i", "c", "claude", jury.Run(), timeout=0.5)
    assert (failure.kind, failure.peer) == ("timed_out", "devin") and "0.5s" in failure.reason
    assert time.monotonic() - started < 10
    assert jury.ASK_SECONDS == 200


def test_ask_sends_its_time_limit_to_the_bridge_and_notes_once_when_the_jurys_own_applied(fake_jury):
    fake_jury.set(peers={"devin": APPROVE, "codex": APPROVE}, missing=["run"])  # its own limits apply
    run = jury.Run()
    jury.ask("devin", "i", "c", "claude", run, timeout=120)
    jury.ask("codex", "i", "c", "claude", run)
    assert len([note for note in run.notes if "own time limit" in note]) == 1
    fake_jury.set(peers={"devin": {**APPROVE, "runs": [None]}})
    run = jury.Run()
    assert isinstance(jury.ask("devin", "i", "c", "claude", run, timeout=120), jury.Answer)
    assert [call["timeout"] for call in fake_jury.calls("run")] == [120] and run.notes == []


@pytest.mark.parametrize("entry", [{"fail": "reply was not a valid review"}, {"none": True}, {"shape": "lgtm"},
                                   {"raise": "boom"}, {"fail": "segfault at line 401x"}])
def test_any_other_failure_is_failed(fake_jury, entry):
    fake_jury.set(peers={"devin": entry})
    failure = jury.ask("devin", "i", "c", "claude", jury.Run())
    assert isinstance(failure, jury.Failure) and failure.kind == "failed" and failure.reason


@pytest.mark.parametrize("findings", ["[blocking] it breaks", {"[minor] a": 1}, [1, 2], [None]])
def test_a_reviewer_whose_findings_are_not_a_list_of_text_failed_so_the_next_one_is_asked(fake_jury, findings):
    """A text read letter by letter would be one finding per character."""
    fake_jury.set(peers={"devin": {"shape": {**CHANGES, "findings": findings}}})
    run = jury.Run()
    failure = jury.ask("devin", "i", "c", "claude", run)
    assert isinstance(failure, jury.Failure) and failure.kind == "failed" and "shape" in failure.reason
    assert run.skipped == {} and run.timed_out == []


def test_each_ask_is_its_own_process_and_the_jury_is_never_imported_here(fake_jury):
    fake_jury.set(peers={"devin": APPROVE, "codex": APPROVE})
    jury.ask("devin", "i", "c", "claude", jury.Run())
    jury.ask("codex", "i", "c", "claude", jury.Run())
    pids = [call["pid"] for call in fake_jury.calls("ask_peer")]
    assert len(set(pids)) == 2
    assert not any("jury_module" in name or name == "cmem_push_jury" for name in sys.modules)


def blocked(match):
    return pytest.raises(jury.JuryError, match=match)


def test_a_jury_missing_a_name_blocks_the_run(fake_jury):
    fake_jury.set(peers={"devin": APPROVE}, missing=["outages"])
    with blocked("could not run.*no outages") as stop:
        jury.ask("devin", "i", "c", "claude", jury.Run())
    assert stop.value.exit_code == 3 and isinstance(stop.value, CmemError)
    with blocked("no outages"):
        jury.reviewers("claude", jury.Run())


def test_no_jury_python_or_module_blocks_the_run(fake_jury, sandbox, monkeypatch):
    fake_jury.set(chain=FOUR, peers={"devin": APPROVE})
    monkeypatch.setenv("CMEM_PUSH_JURY_MODULE", str(sandbox / "gone.py"))
    with blocked("gone.py"):
        jury.reviewers("claude", jury.Run())
    monkeypatch.setenv("CMEM_PUSH_JURY_PYTHON", str(sandbox / "no-python"))
    with blocked("no-python"):
        jury.ask("devin", "i", "c", "claude", jury.Run())
    monkeypatch.delenv("CMEM_PUSH_JURY_PYTHON")  # and the temp HOME has no jury config to find one in
    with blocked("CMEM_PUSH_JURY_PYTHON"):
        jury.ask("devin", "i", "c", "claude", jury.Run())


def test_a_bridge_that_prints_no_answer_blocks_the_run(fake_jury, sandbox, monkeypatch):
    fake_jury.set(peers={"devin": APPROVE})
    broken = sandbox / "python"
    broken.write_text("#!/bin/sh\necho 'Traceback: it broke' >&2\nexit 1\n")
    broken.chmod(0o755)
    monkeypatch.setenv("CMEM_PUSH_JURY_PYTHON", str(broken))
    with blocked("exit 1.*it broke"):
        jury.ask("devin", "i", "c", "claude", jury.Run())


def test_a_bridge_answer_in_a_shape_this_code_does_not_know_blocks_the_run(fake_jury, sandbox, monkeypatch):
    # The bridge ships in this package and names a kind on every failure. One without it is a broken
    # bridge, not a reviewer that failed, so the run stops instead of trying the next reviewer.
    broken = sandbox / "python"
    broken.write_text("#!/bin/sh\ncat >/dev/null\n"
                      "echo '{\"ok\": false, \"peer\": \"devin\", \"model\": null, \"reason\": \"x\", \"seconds\": 1}'\n")
    broken.chmod(0o755)
    monkeypatch.setenv("CMEM_PUSH_JURY_PYTHON", str(broken))
    run = jury.Run()
    with blocked("unknown shape") as stop:
        jury.ask("devin", "i", "c", "claude", run)
    assert stop.value.exit_code == 3 and run.skipped == {} and run.timed_out == []


@pytest.mark.parametrize("wrong", [
    {"findings": "[blocking] it breaks"}, {"findings": {"[minor] a": 1}}, {"findings": [1]}, {"findings": [" "]},
    {"findings": []}, {"verdict": "approve"}, {"verdict": "lgtm"}, {"summary": None},
])
def test_a_review_the_bridge_should_have_refused_blocks_the_run(monkeypatch, wrong):
    # The bridge turns a reviewer's malformed review into a failure. One it passes on as good is a broken
    # bridge, so the run stops, as it does for a failure without a kind.
    said = {"ok": True, "peer": "devin", "model": None, "seconds": 1, "time_limit": "caller", **CHANGES}
    monkeypatch.setattr(jury, "_bridge", lambda request, timeout: said)
    assert jury.ask("devin", "i", "c", "claude", jury.Run()).findings == CHANGES["findings"]
    monkeypatch.setattr(jury, "_bridge", lambda request, timeout: {**said, **wrong})
    with blocked("unknown shape"):
        jury.ask("devin", "i", "c", "claude", jury.Run())


@pytest.mark.parametrize("listed", [
    {"chain": "codex", "models": {}, "outages": {}}, {"chain": [["codex"]], "models": {}, "outages": {}},
    {"chain": [None], "models": {}, "outages": {}}, {"chain": ["codex"], "models": [], "outages": {}},
    {"chain": ["codex"], "models": {}, "outages": "codex"}, {"chain": ["codex"], "models": {}},
])
def test_a_reviewer_list_in_a_shape_this_code_does_not_know_blocks_the_run(monkeypatch, sandbox, listed):
    """A name read letter by letter would be asked as five reviewers."""
    monkeypatch.setattr(jury, "_bridge", lambda request, timeout: listed)
    with blocked("unknown shape"):
        jury.reviewers("claude", jury.Run())


@pytest.mark.parametrize("where", ["instructions", "content"])
def test_a_secret_is_never_sent_to_a_reviewer(fake_jury, where):
    fake_jury.set(peers={"devin": APPROVE})
    key = "ghp_" + "a1B2" * 9
    with blocked("secret pattern; nothing was sent"):
        jury.ask("devin", key if where == "instructions" else "i", key if where == "content" else "c", "claude",
                 jury.Run())
    assert fake_jury.calls() == []


def test_a_run_counts_each_jev_call_and_never_counts_an_unknown_cost_as_free():
    run = jury.Run()
    run.count_jev(0.0002)
    run.count_jev(None)
    run.count_jev(0.0001)
    run.count_jev(None)
    assert run.jev_calls == 4 and run.jev_cost == pytest.approx(0.0003)
    assert run.notes == ["JEV reported no cost for at least one call; jev_cost leaves those calls out"]
