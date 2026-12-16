"""routing.py: which reviewer is asked first."""
import sys
import types

import pytest

from cmem_push import config, jev, reviewing, routing
from fakes.model_fakes import fake_jev, fake_jury  # noqa: F401

SUMMARY = "Title: Fix retries\n\nChanged files:\nsrc/retry.py"


@pytest.fixture
def cfg(git_repo):
    return config.load(git_repo.path)


def pick(choice, confidence=0.9, second=0.05):
    return {"reviewer": {"choice": choice, "confidence": confidence,
                         "probabilities": {choice: confidence, "other": second}}}


def test_jev_picks_the_first_reviewer_and_the_rest_keep_the_jurys_order(cfg, fake_jury, fake_jev):
    fake_jury.set(chain=["codex", "cursor", "devin"])
    fake_jev.set(answers=pick("devin"), cost=0.002)
    run = reviewing.Run()
    route = routing.route(run, cfg, "claude", SUMMARY)
    assert (route.order, route.routed_by) == (["devin", "codex", "cursor"], "jev")
    assert (run.jev_calls, run.jev_cost) == (1, 0.002)
    sent = fake_jev.calls()[0]
    assert sent["state"]["text"] == SUMMARY
    question = sent["questions"]["reviewer"]
    assert question["type"] == "choice" and list(question["criteria"]) == ["codex", "cursor", "devin"]
    assert all(isinstance(text, str) and text for text in question["criteria"].values())


def test_descriptions_come_from_the_config_and_a_reviewer_without_one_still_gets_a_line(git_repo, fake_jury, fake_jev):
    (git_repo.path / ".cmem-push.json").write_text('{"review": {"reviewers": {"codex": "Finds race conditions."}}}')
    fake_jury.set(chain=["codex", "newcomer"])
    fake_jev.set(answers=pick("codex"))
    routing.route(reviewing.Run(), config.load(git_repo.path), "claude", SUMMARY)
    criteria = fake_jev.calls()[0]["questions"]["reviewer"]["criteria"]
    assert criteria["codex"] == "Finds race conditions." and "no description" in criteria["newcomer"]


@pytest.mark.parametrize("answers", [pick("devin", confidence=0.6), pick("devin", second=0.8), pick("needs_review"),
                                     pick("stranger"), {"reviewer": {"choice": "devin"}}])
def test_an_unsure_answer_keeps_the_jurys_order(cfg, fake_jury, fake_jev, answers):
    fake_jury.set(chain=["codex", "devin"])
    fake_jev.set(answers=answers)
    route = routing.route(reviewing.Run(), cfg, "claude", SUMMARY)
    assert (route.order, route.routed_by) == (["codex", "devin"], "jury") and "unsure" in route.detail


def test_one_reviewer_needs_no_question(cfg, fake_jury, fake_jev):
    fake_jury.set(chain=["codex", "devin"], outages={"codex": 4102444800})
    run = reviewing.Run()
    route = routing.route(run, cfg, "claude", SUMMARY)
    assert (route.order, route.routed_by, run.jev_calls) == (["devin"], "jury", 0) and fake_jev.calls() == []


def test_no_reviewer_at_all_is_blocked_and_says_who_was_skipped(cfg, fake_jury, fake_jev):
    fake_jury.set(chain=["codex"], outages={"codex": 4102444800})
    with pytest.raises(reviewing.ReviewBlocked, match="every reviewer was skipped: codex: the jury lists it") as stop:
        routing.route(reviewing.Run(), cfg, "claude", SUMMARY)
    assert stop.value.exit_code == 3
    fake_jury.set(chain=[])
    with pytest.raises(reviewing.ReviewBlocked, match="no reviewer to ask"):
        routing.route(reviewing.Run(), cfg, "claude", SUMMARY)


def test_jev_out_of_reach_is_blocked_and_the_call_is_counted(cfg, fake_jury, fake_jev):
    fake_jury.set(chain=["codex", "devin"])
    fake_jev.set(mode="rpc_error")
    run = reviewing.Run()
    with pytest.raises(jev.JevError) as stop:
        routing.route(run, cfg, "claude", SUMMARY)
    assert stop.value.exit_code == 3 and run.jev_calls == 1


def test_a_ranking_from_policy_wins_and_jev_is_not_asked(cfg, fake_jury, fake_jev, monkeypatch):
    seen = {}

    def rank(config, ledger, reviewers, change):
        seen.update(config=config, ledger=ledger, reviewers=list(reviewers), change=change)
        return types.SimpleNamespace(order=["devin", "gone", "codex"], basis="eval", detail="devin catches most")
    monkeypatch.setitem(sys.modules, "cmem_push.policy", types.SimpleNamespace(rank=rank))
    fake_jury.set(chain=["codex", "cursor", "devin"])
    route = routing.route(reviewing.Run(), cfg, "claude", SUMMARY, change={"paths": ["src/retry.py"]})
    assert (route.order, route.routed_by) == (["devin", "codex", "cursor"], "policy")
    assert "eval" in route.detail and "devin catches most" in route.detail and fake_jev.calls() == []
    assert seen == {"config": cfg, "ledger": None, "reviewers": ["codex", "cursor", "devin"],
                    "change": {"paths": ["src/retry.py"]}}


def test_policy_with_too_little_data_or_a_failure_keeps_the_jev_choice(cfg, fake_jury, fake_jev, monkeypatch):
    fake_jury.set(chain=["codex", "devin"])
    fake_jev.set(answers=pick("devin"))
    monkeypatch.setitem(sys.modules, "cmem_push.policy", types.SimpleNamespace(rank=lambda *args: None))
    assert routing.route(reviewing.Run(), cfg, "claude", SUMMARY).routed_by == "jev"

    def broken(*args):
        raise RuntimeError("no such table: eval_results")
    monkeypatch.setitem(sys.modules, "cmem_push.policy", types.SimpleNamespace(rank=broken))
    run = reviewing.Run()
    assert routing.route(run, cfg, "claude", SUMMARY).routed_by == "jev"
    assert run.notes == ["policy.rank failed (RuntimeError: no such table: eval_results); the JEV choice was kept"]


def test_without_a_policy_module_the_jev_choice_is_used(cfg, fake_jury, fake_jev, monkeypatch):
    monkeypatch.setitem(sys.modules, "cmem_push.policy", None)  # importing it now raises ImportError
    fake_jury.set(chain=["codex", "devin"])
    fake_jev.set(answers=pick("devin"))
    run = reviewing.Run()
    assert routing.route(run, cfg, "claude", SUMMARY).order == ["devin", "codex"] and run.notes == []
