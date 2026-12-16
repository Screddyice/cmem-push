import json
from types import SimpleNamespace

import pytest

from cmem_push import CmemError, ledger, steps


@pytest.fixture
def args():
    return SimpleNamespace(detail={})


@pytest.fixture
def clock(monkeypatch):
    """Each reading is 2.5 seconds after the last, so every step that reads it twice takes 2.5."""
    ticks = iter(range(0, 1000))
    monkeypatch.setattr(steps, "_clock", lambda: next(ticks) * 2.5)


def test_a_clean_step_is_ok_with_its_seconds(args, clock):
    with steps.step(args, "lint") as lint:
        assert lint.outcome == "ok"
    assert args.detail == {"steps": [{"name": "lint", "seconds": 2.5, "outcome": "ok"}]}
    assert lint.seconds == 2.5


@pytest.mark.parametrize("error, outcome", [
    (CmemError("gh is missing"), "blocked"), (CmemError("blocked", exit_code=3), "blocked"),
    (CmemError("tests failed", exit_code=1), "failed"), (CmemError("bad config", exit_code=2), "failed"),
    (ledger.LedgerError("cannot read"), "blocked"), (RuntimeError("crash"), "blocked"),
    (KeyboardInterrupt(), "blocked"),
])
def test_an_error_marks_the_step_and_still_reaches_the_caller(args, clock, error, outcome):
    with pytest.raises(type(error)) as caught:
        with steps.step(args, "test"):
            raise error
    assert caught.value is error
    assert args.detail["steps"] == [{"name": "test", "seconds": 2.5, "outcome": outcome}]


def test_a_step_can_be_marked_without_raising(args, clock):
    with steps.step(args, "test") as test:
        test.fail("2 tests failed")
    with steps.step(args, "review") as review:
        review.block("no reviewer answered")
    with steps.step(args, "deploy") as deploy:
        deploy.skip("nothing to deploy")
    assert [(s["name"], s["outcome"], s["why"]) for s in args.detail["steps"]] == [
        ("test", "failed", "2 tests failed"), ("review", "blocked", "no reviewer answered"),
        ("deploy", "skipped", "nothing to deploy")]
    assert test.outcome == "failed" and all(s["seconds"] == 2.5 for s in args.detail["steps"])


def test_an_error_after_a_mark_decides_the_outcome(args):
    with pytest.raises(CmemError):
        with steps.step(args, "test") as test:
            test.fail("one failed")
            raise CmemError("the runner died")
    assert args.detail["steps"] == [{"name": "test", "seconds": args.detail["steps"][0]["seconds"], "outcome": "blocked"}]


def test_skip_records_a_step_that_did_not_run(args):
    steps.skip(args, "e2e", "no e2e command is set")
    assert args.detail["steps"] == [{"name": "e2e", "seconds": 0.0, "outcome": "skipped", "why": "no e2e command is set"}]


def test_steps_are_listed_in_the_order_they_started_and_add_up(args, clock):
    with steps.step(args, "pr"):
        with steps.step(args, "lint"):
            pass
        steps.skip(args, "e2e", "not set")
        with pytest.raises(CmemError):
            with steps.step(args, "test"):
                raise CmemError("red", exit_code=1)
    assert [(s["name"], s["outcome"]) for s in args.detail["steps"]] == [
        ("pr", "ok"), ("lint", "ok"), ("e2e", "skipped"), ("test", "failed")]
    assert args.detail["steps"][0]["seconds"] > args.detail["steps"][1]["seconds"]  # pr holds the others
    assert steps.render(args).splitlines() == ["pr: 12.5s ok", "lint: 2.5s ok", "e2e: 0.0s skipped (not set)",
                                               "test: 2.5s failed"]
    assert set(steps.OUTCOMES) == {"ok", "failed", "blocked", "skipped"}


def test_real_time_is_measured_and_the_detail_stays_json(args):
    with steps.step(args, "sleep"):
        pass
    seconds = args.detail["steps"][0]["seconds"]
    assert isinstance(seconds, float) and 0 <= seconds < 5 and json.loads(json.dumps(args.detail)) == args.detail


def test_args_without_a_detail_get_one_and_other_detail_is_kept():
    bare = SimpleNamespace()
    steps.skip(bare, "e2e", "not set")
    assert bare.detail["steps"][0]["name"] == "e2e"
    kept = SimpleNamespace(detail={"pr": 7})
    with steps.step(kept, "lint"):
        pass
    assert kept.detail["pr"] == 7 and len(kept.detail["steps"]) == 1
    assert steps.render(SimpleNamespace(detail={})) == "" and steps.render(SimpleNamespace()) == ""


@pytest.mark.parametrize("name", ["", "   ", None, 5])
def test_a_step_needs_a_name(args, name):
    with pytest.raises(ValueError):
        with steps.step(args, name):
            pass
    with pytest.raises(ValueError):
        steps.skip(args, name, "why")
    assert args.detail == {}


def test_the_steps_reach_the_ledger_with_the_run(args, sandbox):
    with steps.step(args, "lint"):
        pass
    steps.skip(args, "e2e", "not set")
    ledger.record_run("pr", "acme/widget", "feat", "a1", "2026-01-01T00:00:00+00:00", 5, "ok", args.detail)
    assert [(s["name"], s["outcome"]) for s in ledger.last("pr")["detail"]["steps"]] == [("lint", "ok"), ("e2e", "skipped")]
