import pytest

from cmem_push import CmemError, jev, jury, reviewing
from cmem_push.reviewing import Finding
from fakes.model_fakes import APPROVE, CHANGES, fake_jev, fake_jury  # noqa: F401

LIMIT = {"fail": "usage limit, resets 5pm"}
SLOW = {"fail": "timed out after 150s"}


def ask(run, order, content="the diff"):
    return reviewing.ask_review(run, order, "Break it.\n", content, "claude")


def test_the_first_reviewer_that_answers_is_the_review(fake_jury):
    fake_jury.set(peers={"codex": CHANGES, "devin": APPROVE}, models={"codex": "gpt-x"})
    run = reviewing.Run()
    review = ask(run, ["codex", "devin"])
    assert (review.reviewer, review.model, review.verdict, review.summary) == (
        "codex", "gpt-x", "changes_requested", "One hole.")
    assert review.findings == [Finding("blocking", "app.py:7 the delete has no tenant filter"),
                               Finding("minor", "app.py:2 unused import")]
    assert [f.text for f in review.blocking] == ["app.py:7 the delete has no tenant filter"]
    assert [(t["peer"], t["outcome"]) for t in review.tried] == [("codex", "answered")]
    assert review.seconds >= 0 and run.skipped == {} and run.timed_out == []
    assert [c["peer"] for c in fake_jury.calls("ask_peer")] == ["codex"]


def test_a_reviewer_out_of_credits_is_skipped_for_the_rest_of_the_run(fake_jury):
    fake_jury.set(peers={"codex": LIMIT, "devin": APPROVE})
    run = reviewing.Run()
    review = ask(run, ["codex", "devin"])
    assert review.reviewer == "devin" and run.skipped == {"codex": "usage limit, resets 5pm"}
    assert [(t["peer"], t["outcome"], t["reason"]) for t in review.tried] == [
        ("codex", "skipped", "usage limit, resets 5pm"), ("devin", "answered", "")]
    again = ask(run, ["codex", "devin"])  # a second round in the same run does not wait on codex or retry it
    assert [t["peer"] for t in again.tried] == ["devin"]
    assert [c["peer"] for c in fake_jury.calls("ask_peer")] == ["codex", "devin", "devin"]


def test_a_timeout_is_recorded_as_a_timeout_and_the_reviewer_is_asked_again_later(fake_jury):
    fake_jury.set(peers={"codex": SLOW, "devin": APPROVE})
    run = reviewing.Run()
    review = ask(run, ["codex", "devin"])
    assert review.reviewer == "devin" and run.timed_out == ["codex"] and run.skipped == {}
    assert review.tried[0]["outcome"] == "timed_out"
    ask(run, ["codex", "devin"])
    assert run.timed_out == ["codex", "codex"]
    assert [c["peer"] for c in fake_jury.calls("ask_peer")] == ["codex", "devin", "codex", "devin"]


def test_every_reviewer_skipped_is_blocked_never_a_pass(fake_jury):
    fake_jury.set(peers={"codex": LIMIT, "devin": {"fail": "not signed in"}})
    run = reviewing.Run()
    run.skip("grok", "the jury lists it as in an outage")
    with pytest.raises(reviewing.ReviewBlocked, match="every reviewer was skipped") as stop:
        ask(run, ["grok", "codex", "devin"])
    assert stop.value.exit_code == 3 and isinstance(stop.value, CmemError)
    for part in ("grok: the jury lists it as in an outage", "codex: usage limit", "devin: not signed in"):
        assert part in str(stop.value)
    assert stop.value.timed_out == [] and [t["peer"] for t in stop.value.tried] == ["codex", "devin"]


def test_no_answer_from_anyone_is_blocked_and_says_who_timed_out(fake_jury):
    fake_jury.set(peers={"codex": SLOW, "cursor": {"fail": "reply was not a valid review"}, "devin": LIMIT})
    run = reviewing.Run()
    with pytest.raises(reviewing.ReviewBlocked, match="no reviewer answered") as stop:
        ask(run, ["codex", "cursor", "devin"])
    assert stop.value.exit_code == 3 and stop.value.timed_out == ["codex"]
    assert [t["outcome"] for t in stop.value.tried] == ["timed_out", "failed", "skipped"]
    assert "cursor: reply was not a valid review" in str(stop.value)


def test_no_reviewers_at_all_is_blocked(fake_jury):
    with pytest.raises(reviewing.ReviewBlocked, match="no reviewer to ask: the jury listed none") as stop:
        ask(reviewing.Run(), [])
    assert stop.value.exit_code == 3


def test_reviewers_all_skipped_before_anyone_was_asked_says_who_and_why(fake_jury, sandbox):
    fake_jury.set(chain=["codex", "devin"], outages={"codex": 9e12, "devin": 9e12}, peers={"devin": APPROVE})
    run = reviewing.Run()
    order = jury.reviewers("claude", run)  # the jury lists both as out, so nobody is left
    with pytest.raises(reviewing.ReviewBlocked, match="every reviewer was skipped") as stop:
        ask(run, order)
    assert stop.value.exit_code == 3 and fake_jury.calls("ask_peer") == []
    assert "codex: the jury lists it as in an outage" in str(stop.value) and "devin: the jury" in str(stop.value)


def test_a_reviewer_skipped_earlier_in_the_run_is_named_when_the_rest_do_not_answer(fake_jury):
    fake_jury.set(chain=["codex", "devin"], outages={"codex": 9e12},
                  peers={"devin": {"fail": "reply was not a valid review"}})
    run = reviewing.Run()
    order = jury.reviewers("claude", run)
    assert order == ["devin"]  # codex is out, so the jury's list leaves it out
    with pytest.raises(reviewing.ReviewBlocked, match="no reviewer answered") as stop:
        ask(run, order)
    assert "codex: the jury lists it as in an outage" in str(stop.value)
    assert "devin: reply was not a valid review" in str(stop.value)


def test_reviewers_given_as_a_generator_are_still_named_when_nobody_answers(fake_jury):
    fake_jury.set(peers={"codex": {"fail": "reply was not a valid review"}, "devin": LIMIT})
    with pytest.raises(reviewing.ReviewBlocked, match="no reviewer answered") as stop:
        ask(reviewing.Run(), (peer for peer in ["codex", "devin"]))
    assert "codex: reply was not a valid review" in str(stop.value) and "devin: usage limit" in str(stop.value)


def test_a_secret_in_the_diff_is_blocked_and_nothing_is_sent(fake_jury):
    fake_jury.set(peers={"devin": APPROVE})
    with pytest.raises(CmemError, match="secret pattern; nothing was sent") as stop:
        ask(reviewing.Run(), ["devin"], content="+TOKEN = 'ghp_" + "a1B2" * 9 + "'")
    assert stop.value.exit_code == 3 and fake_jury.calls() == []
    assert reviewing.has_secret("xoxb-" + "1234567890-abcdefghij") and not reviewing.has_secret("no keys here")


def test_a_jury_that_cannot_run_is_blocked(fake_jury):
    fake_jury.set(peers={"devin": APPROVE}, missing=["chain"])
    with pytest.raises(jury.JuryError) as stop:
        ask(reviewing.Run(), ["devin"])
    assert stop.value.exit_code == 3


def test_parse_findings_reads_the_severity_from_the_prefix():
    parsed = reviewing.parse_findings([
        "[blocking] a.py:1 loses data", "[minor] b.py:2 typo", "  [BLOCKING]: c.py:3 no test",
        "- **[blocking]** d.py:4 secret in log", "2. [Minor] - e.py:5 naming", "f.py:6 something is off",
        "this mentions [blocking] only in passing", "", "   ", 7,
    ])
    assert parsed == [
        Finding("blocking", "a.py:1 loses data"), Finding("minor", "b.py:2 typo"),
        Finding("blocking", "c.py:3 no test"), Finding("blocking", "d.py:4 secret in log"),
        Finding("minor", "e.py:5 naming"), Finding("minor", "f.py:6 something is off", flagged=True),
        Finding("minor", "this mentions [blocking] only in passing", flagged=True),
        Finding("minor", "7", flagged=True),
    ]
    assert str(parsed[0]) == "[blocking] a.py:1 loses data" and str(parsed[5]) == "f.py:6 something is off"


def review_of(findings, verdict="changes_requested", summary="One hole."):
    return reviewing.Review("devin", "swe-2", verdict, summary, reviewing.parse_findings(findings), 4.8, [])


def test_evidence_splits_findings_by_severity_and_leaves_the_verdict_word_out():
    text = reviewing.evidence("Add delete_user.", "ci: success", " app.py | 4 ++++",
                              review_of(CHANGES["findings"] + ["no label on this one"]),
                              ["[blocking] old.py:1 race (fixed in abc123)"])
    assert "changes_requested" not in text and "approve" not in text
    for part in ("Add delete_user.", "Checks on head:\nci: success", "Diff stat:\n app.py | 4 ++++",
                 "An adversarial reviewer (devin) read the diff. Its summary: One hole.",
                 "Blocking findings this round (1), each must be fixed before merge:\n"
                 "[blocking] app.py:7 the delete has no tenant filter",
                 "Minor findings this round (1).", "[minor] app.py:2 unused import",
                 "Findings the reviewer gave no severity (1).", "no label on this one",
                 "what was done about each:\n[blocking] old.py:1 race (fixed in abc123)"):
        assert part in text
    assert text.index("Blocking findings") < text.index("Minor findings") < text.index("no severity")


def test_evidence_of_a_review_that_wants_changes_but_lists_none_is_not_shown_as_clean():
    # The jury bridge refuses such an answer, so this is a Review built some other way. It must
    # still never read like a clean review to the scorer.
    text = reviewing.evidence("Fix typo.", "", "", review_of([], verdict="changes_requested", summary="Hm."), [])
    assert "did not sign off on the change and listed no finding" in text
    assert "changes_requested" not in text and "approve" not in text
    clean = reviewing.evidence("Fix typo.", "", "", review_of([], verdict="approve", summary="Fine."), [])
    assert "did not sign off" not in clean


def test_evidence_of_a_clean_review_says_none_and_still_no_verdict_word():
    text = reviewing.evidence("Fix typo.", "", "", review_of([], verdict="approve", summary="Nothing found."), [])
    assert "approve" not in text
    assert "Blocking findings this round (0), each must be fixed before merge:\nnone" in text
    assert "what was done about each:\nnone" in text and "Checks on head:\nnone" in text
    assert "no severity" not in text


def test_evidence_cuts_the_long_parts_and_keeps_every_finding_whole():
    findings = [f"[blocking] file{i}.py:{i} " + "x" * 300 for i in range(20)]
    text = reviewing.evidence("P" * 50000, "C" * 20000, "S" * 9000, review_of(findings), ["earlier " + "y" * 500])
    assert len(text) <= jev.TEXT_LIMIT
    assert all(finding in text for finding in findings) and "earlier " + "y" * 500 in text
    assert text.count(reviewing.CLIPPED) == 3 and "P" * 5000 in text and "C" * 5000 in text and "S" * 5000 in text
    short = reviewing.evidence("P" * 50000, "ci: success", "S" * 100, review_of(findings), [])
    assert len(short) <= jev.TEXT_LIMIT and "ci: success" in short and "S" * 100 in short  # short parts stay whole
    assert short.count(reviewing.CLIPPED) == 1 and "P" * 15000 in short


def test_merge_score_is_one_noul_question_on_the_evidence(fake_jev):
    fake_jev.set(answers={"safe_to_merge": {"noul": 0.84}}, cost=0.0002)
    run = reviewing.Run()
    assert reviewing.merge_score(run, "the evidence") == 0.84
    assert (run.jev_calls, run.jev_cost) == (1, 0.0002)
    call, = fake_jev.calls()
    assert call["state"] == {"text": "the evidence"} and list(call["questions"]) == ["safe_to_merge"]
    question = call["questions"]["safe_to_merge"]
    assert question["type"] == "noul" and set(question["criteria"]) == {"true", "false"}
    assert question["instructions"] == "Is this pull request safe to merge into staging?"
    reviewing.merge_score(run, "more", into="main")
    assert fake_jev.calls()[1]["questions"]["safe_to_merge"]["instructions"].endswith("into main?")
    assert run.jev_calls == 2 and run.jev_cost == pytest.approx(0.0004)


def test_a_score_whose_cost_jev_did_not_report_is_noted_not_counted_as_free(fake_jev):
    fake_jev.set(answers={"safe_to_merge": {"noul": 0.9}}, cost=0.0002)
    run = reviewing.Run()
    reviewing.merge_score(run, "the evidence")
    fake_jev.set(answers={"safe_to_merge": {"noul": 0.9}}, mode="no_usage")
    assert reviewing.merge_score(run, "more evidence") == 0.9
    assert (run.jev_calls, run.jev_cost) == (2, 0.0002)
    assert len(run.notes) == 1 and "JEV reported no cost" in run.notes[0]


def test_a_jev_that_cannot_be_reached_is_blocked_never_a_score(fake_jev):
    fake_jev.set(mode="silent")
    run = reviewing.Run()
    with pytest.raises(CmemError) as stop:
        reviewing.merge_score(run, "the evidence")
    assert stop.value.exit_code == 3 and run.jev_calls == 1  # it was sent, and may have been billed


@pytest.mark.parametrize("noul", ["likely", None, 1.2, -0.1, True])
def test_an_answer_without_a_number_is_blocked_never_a_score(fake_jev, noul):
    fake_jev.set(answers={"safe_to_merge": {"noul": noul}}, cost=0.0002)
    run = reviewing.Run()
    with pytest.raises(reviewing.ReviewBlocked, match="no score") as stop:
        reviewing.merge_score(run, "the evidence")
    assert stop.value.exit_code == 3  # the contract: no score is blocked, not a failed gate
    assert (run.jev_calls, run.jev_cost) == (1, 0.0002)  # it was asked and billed all the same


def test_evidence_too_long_to_score_whole_is_blocked_and_not_sent(fake_jev):
    fake_jev.set(answers={"safe_to_merge": {"noul": 0.99}})
    with pytest.raises(reviewing.ReviewBlocked, match="29,001 characters"):
        reviewing.merge_score(reviewing.Run(), "e" * (jev.TEXT_LIMIT + 1))
    assert fake_jev.sent() == []


def test_evidence_that_fits_in_characters_but_not_in_bytes_is_blocked_and_not_sent(fake_jev):
    """JEV's request limit is in bytes. Evidence in a script that takes several bytes a character
    was cut to fit, without a word, and a finding at the end was gone before the change was scored."""
    fake_jev.set(answers={"safe_to_merge": {"noul": 0.99}})
    evidence = "\u8bc4" * 26_000 + "\n[blocking] the gate passes a failing test"
    assert len(evidence) <= jev.TEXT_LIMIT
    with pytest.raises(reviewing.ReviewBlocked, match="nothing was sent") as stop:
        reviewing.merge_score(reviewing.Run(), evidence)
    assert stop.value.exit_code == 3
    assert fake_jev.sent() == []


def test_evidence_with_a_secret_is_blocked_and_not_sent(fake_jev):
    fake_jev.set(answers={"safe_to_merge": {"noul": 0.99}})
    run = reviewing.Run()
    with pytest.raises(CmemError, match="secret pattern; nothing was sent") as stop:
        reviewing.merge_score(run, "finding: the diff adds sk-" + "a" * 30)
    assert stop.value.exit_code == 3 and fake_jev.sent() == [] and run.jev_calls == 0


def test_the_default_instructions_tell_the_reviewer_the_rule_the_jury_enforces():
    assert "Any finding, even a minor one, means changes_requested" in " ".join(reviewing.INSTRUCTIONS.split())
    assert "[blocking]" in reviewing.INSTRUCTIONS and "[minor]" in reviewing.INSTRUCTIONS


@pytest.mark.parametrize("room", [0, 1, 20, 60, 100, 400])
def test_cut_parts_never_take_more_room_than_there_is(room):
    """With very little room the cut marks alone used to go over, and the review was then blocked as too long."""
    parts = reviewing._fit(["p" * 5000, "c" * 5000, "s" * 5000], room)
    assert sum(map(len, parts)) <= room
