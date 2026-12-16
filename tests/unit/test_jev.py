import json
import math

import pytest

from cmem_push import CmemError, jev, proc, secrets
from fakes.model_fakes import FAKES, fake_jev  # noqa: F401

CHOICE = {"reviewer": {"type": "choice", "criteria": {"devin": "big refactors", "codex": "logic errors"},
                       "instructions": "Which reviewer fits this change?"}}
NOUL = {"safe": {"type": "noul", "criteria": {"true": "safe", "false": "not safe"},
                 "instructions": "Is this safe to merge?"}}
PICKED = {"reviewer": {"choice": "codex", "confidence": 0.91, "probabilities": {"codex": 0.91, "devin": 0.09}}}


def test_decide_does_the_handshake_then_one_call_and_returns_answers_and_cost(fake_jev):
    fake_jev.set(answers=PICKED, cost=0.0004)
    result = jev.decide("a small change", CHOICE, context="repo rules")
    assert result["answers"] == PICKED and result["cost"] == 0.0004 and result["clipped"] is False
    sent = fake_jev.sent()
    assert [m.get("method") for m in sent] == ["initialize", "notifications/initialized", "tools/call"]
    assert sent[2]["params"] == {"name": "jev_decide", "arguments": {
        "state": {"text": "a small change", "context": "repo rules"}, "questions": CHOICE}}


def test_no_context_sends_no_context_key(fake_jev):
    fake_jev.set(answers={"safe": {"noul": 0.9}})
    jev.decide("text", NOUL)
    assert fake_jev.calls()[0]["state"] == {"text": "text"}


def test_text_and_context_are_capped(fake_jev):
    fake_jev.set(answers={"safe": {"noul": 0.5}})
    result = jev.decide("a" * 40000, NOUL, context="b" * 30000)
    state = fake_jev.calls()[0]["state"]
    assert len(state["text"]) == 29000 == jev.TEXT_LIMIT
    assert len(state["context"]) == 20000 == jev.CONTEXT_LIMIT
    assert result["clipped"] is True


def test_a_request_over_the_byte_limit_is_cut_until_it_fits(fake_jev):
    fake_jev.set(answers={"safe": {"noul": 0.5}})
    result = jev.decide("é" * 29000, NOUL)  # 29,000 characters, but far more than 60,000 bytes on the wire
    arguments = fake_jev.calls()[0]
    assert len(json.dumps(arguments).encode()) <= jev.REQUEST_BYTES
    assert 5000 < len(arguments["state"]["text"]) < 29000 and set(arguments["state"]["text"]) == {"é"}
    assert result["clipped"] is True


def test_an_answer_given_only_as_text_is_read(fake_jev):
    fake_jev.set(answers={"safe": {"noul": 0.83}}, cost=0.001, mode="text")
    assert jev.decide("text", NOUL) == {"answers": {"safe": {"noul": 0.83}}, "cost": 0.001, "clipped": False}


@pytest.mark.parametrize("mode, why", [
    ("exit", "startup failed"), ("silent", "no answer"), ("garbage", "no answer"),
    ("rpc_error", "internal error"), ("is_error", "answered with an error: request over"), ("no_answers", "answers"),
])
def test_a_jev_that_cannot_answer_is_none_and_names_why(fake_jev, mode, why):
    fake_jev.set(answers={"safe": {"noul": 0.99}}, mode=mode)
    assert jev.decide("text", NOUL) is None
    with pytest.raises(jev.JevError, match=why) as blocked:
        jev.must_decide("text", NOUL)
    assert blocked.value.exit_code == 3 and isinstance(blocked.value, CmemError)


def test_a_refused_handshake_is_blocked_even_when_an_answer_follows(fake_jev):
    fake_jev.set(answers={"safe": {"noul": 0.99}}, mode="init_error")
    assert jev.decide("text", NOUL) is None
    with pytest.raises(jev.JevError, match="refused the handshake: .*unsupported protocol version"):
        jev.must_decide("text", NOUL)
    assert fake_jev.calls() == [], "a call may be billed, so none is made after a refused handshake"


def test_a_server_that_insists_on_the_handshake_still_answers(sandbox, monkeypatch):
    monkeypatch.setenv("CMEM_PUSH_JEV", str(FAKES / "strict_mcp"))
    assert jev.must_decide("text", NOUL, timeout=10)["answers"] == {"safe": {"noul": 0.9}}


@pytest.mark.parametrize("empty", [{}, None, [], "0.9"])
def test_an_empty_answer_to_a_question_is_not_an_answer(fake_jev, empty):
    fake_jev.set(answers={"safe": empty})
    assert jev.decide("text", NOUL) is None
    with pytest.raises(jev.JevError, match="no answer for: safe"):
        jev.must_decide("text", NOUL)


@pytest.mark.parametrize("cost", ["free", None, True, -0.01, math.nan, math.inf, {"usd": 1}])
def test_a_cost_jev_did_not_report_as_a_number_is_unknown_not_free(fake_jev, cost):
    fake_jev.set(answers={"safe": {"noul": 0.9}}, cost=cost)
    assert jev.decide("text", NOUL)["cost"] is None


def test_an_answer_without_usage_has_an_unknown_cost_and_a_reported_zero_is_zero(fake_jev):
    fake_jev.set(answers={"safe": {"noul": 0.9}}, mode="no_usage")
    assert jev.decide("text", NOUL) == {"answers": {"safe": {"noul": 0.9}}, "cost": None, "clipped": False}
    fake_jev.set(answers={"safe": {"noul": 0.9}}, cost=0)
    assert jev.decide("text", NOUL)["cost"] == 0.0


def test_a_missing_launcher_is_none_and_blocked(sandbox, monkeypatch):
    monkeypatch.setenv("CMEM_PUSH_JEV", str(sandbox / "no-jev"))
    assert jev.decide("text", NOUL) is None
    with pytest.raises(jev.JevError, match="no-jev"):
        jev.must_decide("text", NOUL)


def test_a_slow_jev_times_out_and_is_not_asked_again(fake_jev):
    fake_jev.set(mode="hang", seconds=5)
    with pytest.raises(jev.JevError, match="timed out after 0.3s.*not asked again"):
        jev.must_decide("text", NOUL, timeout=0.3)


def test_a_failed_request_is_sent_once_never_retried(fake_jev):
    fake_jev.set(mode="silent")
    assert jev.decide("text", NOUL) is None
    assert len(fake_jev.calls()) == 1


def test_an_answer_that_leaves_a_question_out_is_not_an_answer(fake_jev):
    fake_jev.set(answers={"other": {"noul": 0.9}})
    with pytest.raises(jev.JevError, match="safe"):
        jev.must_decide("text", NOUL)
    assert jev.decide("text", NOUL) is None


@pytest.mark.parametrize("where", ["text", "context", "questions"])
def test_a_secret_is_never_sent(fake_jev, where):
    key = "ghp_" + "a1B2" * 9
    questions = {"safe": {**NOUL["safe"], "instructions": key}} if where == "questions" else NOUL
    with pytest.raises(jev.JevError, match="secret pattern; nothing was sent"):
        jev.decide(key if where == "text" else "text", questions, context=key if where == "context" else None)
    assert fake_jev.sent() == []


@pytest.mark.parametrize("sample", [
    "AKIA" + "ABCDEFGHIJKLMNOP", "-----BEGIN RSA " + "PRIVATE KEY-----", "ghs_" + "x" * 36, "sk-" + "a" * 30,
    "xoxb-" + "1234567890-abcdefghij",
])
def test_has_secret_knows_the_patterns(sample):
    assert secrets.has_secret(f"token = {sample}") and not secrets.has_secret("token = os.environ['TOKEN']")
    assert not secrets.has_secret(None) and not secrets.has_secret("")


def test_jev_refuses_with_the_one_pattern_in_secrets():
    assert jev.SECRET is secrets.SECRET and jev.has_secret is secrets.has_secret


@pytest.mark.parametrize("questions", [
    {}, {"Bad-Id": NOUL["safe"]}, {"9lives": NOUL["safe"]}, {f"q{i}": NOUL["safe"] for i in range(11)}, ["safe"],
])
def test_questions_jev_would_refuse_are_a_caller_error_before_anything_is_sent(fake_jev, questions):
    with pytest.raises(ValueError):
        jev.decide("text", questions)
    assert fake_jev.sent() == []


def answer(choice="codex", confidence=0.9, **odds):
    return {"choice": choice, "confidence": confidence, "probabilities": odds or {"codex": 0.9, "devin": 0.1}}


def test_settled_gives_the_label_only_when_jev_is_sure():
    assert jev.settled(answer()) == "codex"
    assert jev.settled(answer(confidence=0.79)) is None                              # under the threshold
    assert jev.settled(answer(confidence=0.80, codex=0.80, devin=0.20)) == "codex"   # exactly on it
    assert jev.settled(answer(confidence=0.85, codex=0.55, devin=0.45)) is None      # top two too close
    assert jev.settled(answer(confidence=0.9, codex=0.6, devin=0.4)) == "codex"      # a gap of exactly 0.20
    assert jev.settled(answer(choice="needs_review", needs_review=0.95, codex=0.05)) is None
    assert jev.settled(answer(confidence=0.7), threshold=0.6) == "codex"
    assert jev.settled(answer(codex=0.9, devin=0.1), gap=0.9) is None
    assert jev.settled(answer(codex=1.0)) == "codex"                                 # a single label has no gap


@pytest.mark.parametrize("broken", [
    None, {}, "codex", {"choice": "codex"}, {"choice": "codex", "confidence": "high", "probabilities": {}},
    {"choice": 7, "confidence": 0.9, "probabilities": {"a": 0.9}},
    {"choice": "codex", "confidence": math.nan, "probabilities": {"codex": 1.0}},
    {"choice": "codex", "confidence": 0.9, "probabilities": [0.9, 0.1]},
])
def test_settled_reads_a_malformed_answer_as_unsure(broken):
    assert jev.settled(broken) is None


def test_probability_is_a_number_from_zero_to_one_or_nothing():
    assert jev.probability({"noul": 0.84}) == 0.84 and jev.probability({"noul": 1}) == 1.0
    assert jev.probability({"noul": 0}) == 0.0
    for broken in (None, {}, {"noul": "0.9"}, {"noul": True}, {"noul": 1.2}, {"noul": -0.1}, {"noul": math.nan}, 0.9):
        assert jev.probability(broken) is None


@pytest.mark.parametrize("text", [None, 7, ["x"]])
def test_a_reply_part_whose_text_is_not_text_is_blocked_not_a_crash(text):
    hello = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {}})
    reply = json.dumps({"jsonrpc": "2.0", "id": 2, "result": {"content": [{"type": "text", "text": text}]}})
    with pytest.raises(jev.JevError, match="not JSON"):
        jev._result(proc.Result(0, f"{hello}\n{reply}", ""))


def test_an_answer_to_a_call_that_was_never_sent_is_not_used():
    reply = json.dumps({"jsonrpc": "2.0", "id": 2, "result": {"structuredContent": {"answers": {"safe": {"noul": 1}}}}})
    with pytest.raises(jev.JevError, match="gave no answer"):
        jev._result(proc.Result(0, reply, ""))


@pytest.mark.parametrize("answer", [{"noul": None}, {"noul": "0.9"}, {"noul": 1.4}, {"unexpected": 1}])
def test_a_yes_no_answer_without_a_probability_is_no_answer(fake_jev, answer):
    fake_jev.set(answers={"safe": answer})
    fake_jev.set(answers={"safe": answer}, cost=0.0003)
    with pytest.raises(jev.JevError, match="no usable answer.*safe") as stop:
        jev.must_decide("text", NOUL)
    assert stop.value.answered and stop.value.cost == 0.0003 and not stop.value.refused  # billed all the same
    assert jev.decide("text", NOUL) is None


def test_settled_refuses_a_choice_that_is_not_the_likeliest_label():
    assert jev.settled({"choice": "devin", "confidence": 0.95, "probabilities": {"codex": 0.91, "devin": 0.09}}) is None
    assert jev.settled({"choice": "ghost", "confidence": 0.95, "probabilities": {"codex": 0.91, "devin": 0.09}}) is None


def test_would_cut_says_when_the_request_is_over_the_byte_limit_and_sends_nothing(fake_jev):
    question = {"q": {"type": "noul", "criteria": {"true": "yes", "false": "no"}, "instructions": "?"}}
    assert jev.would_cut("short", question) is False
    assert jev.would_cut("e" * (jev.TEXT_LIMIT + 1), question) is True  # over the character limit
    assert jev.would_cut("\u8bc4" * 26_000, question) is True  # inside it, but over the bytes of the request
    assert jev.would_cut("short", question, context="c" * (jev.CONTEXT_LIMIT + 1)) is True
    assert fake_jev.sent() == []


def test_an_unusable_answer_carries_the_usable_ones(fake_jev):
    questions = {"good": NOUL["safe"], "bad": NOUL["safe"]}
    fake_jev.set(answers={"good": {"noul": 0.9}, "bad": {"noul": "yes"}})
    with pytest.raises(jev.JevError, match="no usable answer for: bad") as stop:
        jev.must_decide("text", questions)
    assert stop.value.usable == {"good": {"noul": 0.9}}
    assert jev.JevError("x").usable == {}
