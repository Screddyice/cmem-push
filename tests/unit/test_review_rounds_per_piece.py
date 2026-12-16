"""judging.py: which reviewer takes a piece's next round: one that has not answered on that piece yet."""
import json
import re

import pytest

from cmem_push import config, judging, jury, reviewing

NAMES = ["src/alpha.py", "src/beta.py", "src/gamma.py"]


def file_diff(name, lines=30):
    body = "".join(f"+{name} line {n} {'x' * 40}\n" for n in range(lines))
    return (f"diff --git a/{name} b/{name}\nnew file mode 100644\n--- /dev/null\n+++ b/{name}\n"
            f"@@ -0,0 +1,{lines} @@\n{body}")


@pytest.fixture
def judge(git_repo, monkeypatch):
    """judge(reviewers, silent, low, found): three pieces of one file each, one lane. silent holds the (reviewer,
    piece) pairs that give no answer, low those that score 0.5 and not 0.9, found what a pair reports.
    Returns the outcome and who was asked about what, in order; piece 0 is the whole diff."""
    def use(reviewers, silent=(), low=(), found=None, rounds=3, whole=100):
        (git_repo.path / ".cmem-push.json").write_text(json.dumps(
            {"limits": {"diff_bytes": whole, "piece_bytes": 2000}, "review": {"lanes": 1, "max_rounds": rounds}}))
        asked = []

        def piece_of(text):
            named = re.search(r"piece (\d+) of", text)
            return int(named[1]) if named else 0

        def ask_review(run, peers, instructions, content, author, where=""):
            piece, tried = piece_of(instructions), []
            for peer in peers:
                asked.append((peer, piece))
                said = (peer, piece) not in silent
                tried.append({"peer": peer, "model": None, "outcome": "answered" if said else jury.TIMED_OUT,
                              "reason": "" if said else "no answer in 1s", "seconds": 1.0})
                if said:
                    second = "REPORTED FROM ANOTHER PIECE" in content
                    text = None if second else (found or {}).get((peer, piece))
                    return reviewing.Review(peer, None, "changes_requested" if text else "approve", "s",
                                            reviewing.parse_findings([text] if text else []), 1.0, tried)
            raise reviewing.ReviewBlocked("no reviewer answered", tried)

        def merge_score(run, evidence, into="staging"):
            reviewer = re.search(r"An adversarial reviewer \((\w+)\)", evidence)[1]
            return 0.5 if (reviewer, piece_of(evidence)) in low else 0.9

        monkeypatch.setattr(reviewing, "ask_review", ask_review)
        monkeypatch.setattr(reviewing, "merge_score", merge_score)
        subject = judging.Subject(pr_text="Title: Big change", diff="".join(map(file_diff, NAMES)), stat="3 files",
                                  checks="ci: success", names=NAMES)
        use.asked = asked
        return judging.judge(reviewing.Run(), config.load(git_repo.path), reviewers, subject), asked
    return use


def test_a_reviewer_that_answered_only_on_other_pieces_takes_the_next_round_of_a_low_piece(judge):
    outcome, asked = judge(["one", "two"], silent=[("one", 2)], low=[("one", 1)])
    assert asked == [("one", 1), ("one", 2), ("two", 2), ("two", 3), ("two", 1)]
    assert (outcome.decision, outcome.score, len(outcome.rounds)) == ("pass", 0.9, 2)


def test_each_low_piece_gets_its_own_new_reviewer_and_one_that_was_silent_there_is_still_new(judge):
    outcome, asked = judge(["one", "two", "three"], silent=[("one", 2)], low=[("one", 1), ("two", 2)])
    assert asked[4:] == [("two", 1), ("one", 2), ("three", 2)]
    assert (outcome.decision, len(outcome.rounds)) == ("pass", 2)


def test_nobody_new_for_one_low_piece_is_unsure_and_asks_nobody_again(judge):
    """Round 2 uses up both reviewers on piece 1. Others are left for other pieces, and that does not help it."""
    outcome, asked = judge(["one", "two"], silent=[("one", 2)], low=[("one", 1), ("two", 1)])
    assert asked.count(("one", 1)) == asked.count(("two", 1)) == 1
    assert (outcome.decision, outcome.score, len(outcome.rounds)) == ("unsure", 0.5, 2)
    assert "no other reviewer is left to ask about piece 1" in outcome.reason


def test_the_rounds_still_end_at_max_rounds(judge):
    everyone = ["one", "two", "three", "four"]
    outcome, asked = judge(everyone, low=[(peer, 1) for peer in everyone], rounds=3)
    assert [peer for peer, piece in asked if piece == 1] == ["one", "two", "three"]
    assert (outcome.decision, len(outcome.rounds)) == ("unsure", 3)


def test_a_reviewer_of_the_whole_diff_has_seen_every_piece_cut_from_it(judge):
    outcome, asked = judge(["one", "two"], silent=[("two", 0)], low=[("one", 0)], whole=50_000)
    assert asked == [("one", 0), ("two", 0), ("two", 1), ("two", 2), ("two", 3)]
    assert outcome.decision == "pass"


def test_when_the_only_new_reviewer_gives_no_answer_the_review_is_blocked(judge):
    """Cut smaller, every piece holds lines that one or two has answered on, so nobody is asked again."""
    with pytest.raises(reviewing.ReviewBlocked):
        judge(["one", "two"], silent=[("one", 2), ("two", 1)], low=[("one", 1)])
    assert judge.asked[-1] == ("two", 1)


def test_a_second_look_in_a_later_round_goes_to_one_that_never_answered_on_that_piece(judge):
    """Round 2: two finds something about src/beta.py in piece 1. two reviewed piece 2 itself in round 1."""
    outcome, asked = judge(["one", "two"], silent=[("one", 2)], low=[("one", 1)],
                           found={("two", 1): "[blocking] src/beta.py:3 wrong sign"})
    assert asked[4:] == [("two", 1), ("one", 2)]
    assert outcome.decision == "fail", "one gave no answer there, so the finding stands"


def test_a_reviewer_that_gave_a_second_look_on_a_piece_does_not_take_its_next_round(judge):
    """Round 1: two finds something about src/alpha.py in piece 3 and is asked again on piece 1, where it is."""
    outcome, asked = judge(["one", "two", "three"], silent=[("one", 2)], low=[("one", 1)],
                           found={("two", 3): "[blocking] src/alpha.py:3 wrong sign"})
    assert asked[3:] == [("two", 3), ("two", 1), ("three", 1)]
    assert (outcome.decision, len(outcome.rounds)) == ("pass", 2)
