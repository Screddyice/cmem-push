"""judging.py and proving.py: the pieces of a big diff are reviewed and proven in lanes, several at once."""
import json
import os
import random
import re
import signal
import subprocess
import threading
import time
from pathlib import Path

import pytest

from cmem_push import config, judging, jury, proc, progress, proving, reviewing
from fakes.model_fakes import SERVED, fake_router  # noqa: F401


def file_diff(name, lines=30):
    body = "".join(f"+{name} line {n} {'x' * 40}\n" for n in range(lines))
    return f"diff --git a/{name} b/{name}\nnew file mode 100644\n--- /dev/null\n+++ b/{name}\n@@ -0,0 +1,{lines} @@\n{body}"


NAMES = [f"src/mod{n}.py" for n in range(1, 9)]  # eight files, one to a piece of 2,000 bytes


def subject():
    return judging.Subject(pr_text="Title: Big change", diff="".join(file_diff(name) for name in NAMES),
                           stat="8 files", checks="ci: success", names=NAMES)


def load(git_repo, lanes):
    (git_repo.path / ".cmem-push.json").write_text(json.dumps(
        {"limits": {"diff_bytes": 5000, "piece_bytes": 2000}, "review": {"lanes": lanes}}))
    return config.load(git_repo.path)


def piece_of(text) -> int:
    return int(re.search(r"piece (\d+) of", text)[1])


class Calls:
    """The reviewer and the scorer, answering by what they are sent and counting the calls in flight at
    once. answers(reviewer, piece, second_look) is a review dict, or None for no answer."""

    def __init__(self, answers, scores, delay=0.05):
        self.answers, self.scores, self.delay = answers, scores, delay
        self.lock, self.now, self.most, self.log = threading.Lock(), 0, 0, []

    def ask_review(self, run, reviewers, instructions, content, author, where=""):
        with self.lock:
            self.now += 1
            self.most = max(self.most, self.now)
        time.sleep(self.delay)
        piece, second, tried = piece_of(instructions), "REPORTED FROM ANOTHER PIECE" in content, []
        try:
            for peer in reviewers:
                with self.lock:
                    self.log.append((piece, peer, second))
                said = self.answers(peer, piece, second)
                tried.append({"peer": peer, "model": None, "outcome": "answered" if said else jury.TIMED_OUT,
                              "reason": "" if said else "no answer in 1s", "seconds": 1.0})
                if said:
                    return reviewing.Review(peer, None, said["verdict"], "s", reviewing.parse_findings(said["findings"]),
                                            1.0, tried)
            raise reviewing.ReviewBlocked("no reviewer answered", tried)
        finally:
            with self.lock:
                self.now -= 1

    def merge_score(self, run, evidence, into="staging"):
        run.count_jev(0.001)
        reviewer = re.search(r"An adversarial reviewer \((\w+)\)", evidence)[1]
        return self.scores(reviewer, piece_of(evidence))


@pytest.fixture
def calls(monkeypatch):
    def use(answers, scores=lambda reviewer, piece: 0.9, delay=0.05):
        fake = Calls(answers, scores, delay)
        monkeypatch.setattr(reviewing, "ask_review", fake.ask_review)
        monkeypatch.setattr(reviewing, "merge_score", fake.merge_score)
        return fake
    return use


def review(verdict="approve", *findings):
    return {"verdict": verdict, "findings": list(findings)}


def test_pieces_are_reviewed_at_the_same_time_and_one_lane_takes_one_at_a_time(git_repo, calls):
    fake = calls(lambda peer, piece, second: review())
    outcome = judging.judge(reviewing.Run(), load(git_repo, 4), ["codex"], subject())
    assert (outcome.decision, outcome.pieces) == ("pass", 8)
    assert fake.most == 4, "four lanes keep four pieces in flight"
    assert [part.index for part in outcome.rounds[0].parts] == list(range(1, 9)), "parts come back in piece order"
    fake = calls(lambda peer, piece, second: review())
    judging.judge(reviewing.Run(), load(git_repo, 1), ["codex"], subject())
    assert fake.most == 1


def test_the_same_answers_give_the_same_outcome_with_one_lane_and_with_four(git_repo, calls):
    """Round 1: piece 2 scores low, piece 3 has a blocking finding its proof disputes, piece 5 one about another
    piece's file that the second look does not see again, piece 7 a minor one. Round 2 asks devin about piece 2."""
    def answers(peer, piece, second):
        if second:
            return review()
        if peer == "codex" and piece == 5:
            return review("changes_requested", "[blocking] src/mod6.py never closes the file")
        if piece == 7:
            return review("changes_requested", "[minor] src/mod7.py: a long line")
        if peer == "codex" and piece == 3:
            return review("changes_requested", "[blocking] the retry loop never ends")
        return review()

    def scores(reviewer, piece):
        return 0.5 if (reviewer, piece) == ("codex", 2) else 0.9 - piece / 100

    def proved(item):
        item.state, item.why = judging.DISPUTED, f"the test for piece {item.piece} passes"

    seen = []
    for lanes in (1, 4):
        calls(answers, scores, delay=0.01 * (lanes == 4))
        run = reviewing.Run()
        outcome = judging.judge(run, load(git_repo, lanes), ["codex", "devin"], subject(), prove=proved)
        seen.append((outcome, run.notes, run.jev_calls, round(run.jev_cost, 6)))
    assert seen[0] == seen[1]
    outcome = seen[0][0]
    assert (outcome.decision, len(outcome.rounds)) == ("pass", 2)
    assert [part.index for part in outcome.rounds[1].parts] == [2]
    assert [(item.piece, item.state) for item in outcome.rounds[0].items] == [
        (3, "disputed"), (5, "disputed"), (7, "")]


def test_a_lane_with_no_score_stops_the_round_with_the_same_error_and_starts_no_new_piece(git_repo, calls,
                                                                                         monkeypatch):
    def scores(reviewer, piece):
        if piece == 3:
            raise reviewing.ReviewBlocked("JEV answered the merge-score question without a number, so there is no score")
        return 0.9

    fake = calls(lambda peer, piece, second: review(), scores)
    fake.delay = 0.0
    slow = fake.ask_review

    def ask_review(run, reviewers, instructions, content, author, where=""):
        time.sleep({1: 0.1, 2: 0.5}.get(piece_of(instructions), 0))  # 3 starts after 1 and fails while 2 runs
        return slow(run, reviewers, instructions, content, author, where)
    monkeypatch.setattr(reviewing, "ask_review", ask_review)
    scored, real = [], fake.merge_score
    monkeypatch.setattr(reviewing, "merge_score", lambda run, evidence, into="staging": (
        scored.append(piece_of(evidence)), real(run, evidence, into))[1])
    with pytest.raises(reviewing.ReviewBlocked, match="without a number, so there is no score") as caught:
        judging.judge(reviewing.Run(), load(git_repo, 2), ["codex"], subject())
    assert caught.value.exit_code == 3
    assert sorted({piece for piece, _, _ in fake.log}) == [1, 2, 3], "no piece started after the error"
    assert sorted(scored) == [1, 2, 3], "piece 2, in flight, was allowed to finish"


def test_while_every_reviewer_answers_the_order_never_depends_on_which_lane_finishes_first(git_repo, calls,
                                                                                            monkeypatch):
    """Only a reviewer that gave no answer moves in the order, so lanes that finish in a random order still
    ask the first reviewer first on every piece and give the same outcome."""
    def answers(peer, piece, second):
        return review("changes_requested", "[minor] a long line") if peer == "codex" and piece % 2 else review()

    seen = []
    for attempt in range(6):
        fake = calls(answers, delay=0.0)
        slow, pause = fake.ask_review, random.Random(attempt)
        monkeypatch.setattr(reviewing, "ask_review", lambda *args, **kw: (
            time.sleep(pause.random() / 50), slow(*args, **kw))[1])
        outcome = judging.judge(reviewing.Run(), load(git_repo, 4), ["codex", "devin"], subject())
        assert {peer for _, peer, _ in fake.log} == {"codex"}
        seen.append(outcome)
    assert all(outcome == seen[0] for outcome in seen)


def test_a_reviewer_that_gave_no_answer_is_asked_last_by_the_pieces_that_start_after(git_repo, calls):
    for lanes in (1, 3):
        fake = calls(lambda peer, piece, second: None if peer == "slow" else review())
        outcome = judging.judge(reviewing.Run(), load(git_repo, lanes), ["slow", "codex"], subject())
        assert outcome.decision == "pass"
        asked_slow = [piece for piece, peer, _ in fake.log if peer == "slow"]
        assert len(asked_slow) == lanes, "only the pieces already in flight waited on it"
        later = [(piece, peer) for piece, peer, _ in fake.log if piece > lanes]
        assert {peer for _, peer in later} == {"codex"}


def test_after_a_miss_only_the_pieces_that_had_not_started_ask_someone_else_first(git_repo, calls, monkeypatch):
    """codex misses piece 1 only. When that miss lands decides who later pieces ask first, as documented."""
    for wait, first in ((0, "devin"), (1.0, "codex")):  # the miss lands early, then after every piece started
        fake = calls(lambda peer, piece, second: None if (peer, piece) == ("codex", 1) else review(), delay=0.05)
        real = fake.ask_review
        monkeypatch.setattr(reviewing, "ask_review", lambda run, peers, instructions, *rest, **kw: (
            time.sleep(wait if piece_of(instructions) == 1 else 0), real(run, peers, instructions, *rest, **kw))[1])
        judging.judge(reviewing.Run(), load(git_repo, 2), ["codex", "devin"], subject())
        assert [peer for piece, peer, _ in fake.log if piece == 8] == [first]


def test_a_miss_from_any_lane_reaches_on_miss_whole(git_repo, calls):
    calls(lambda peer, piece, second: None if peer == "slow" else review())
    missed = []

    def on_miss(number, asked):
        missed.append((number, asked["peer"]))
        time.sleep(0.01)

    judging.judge(reviewing.Run(), load(git_repo, 4), ["slow", "codex"], subject(), on_miss=on_miss)
    assert missed == [(1, "slow")] * 4


def test_a_run_shared_by_lanes_keeps_exact_books():
    run = reviewing.Run()

    def work():
        for _ in range(2000):
            run.count_jev(0.5)
            run.count_jev(None)
            run.skip("codex", "usage limit")
    threads = [threading.Thread(target=work) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert (run.jev_calls, run.jev_cost) == (24000, 6000.0)
    assert run.notes == ["JEV reported no cost for at least one call; jev_cost leaves those calls out"]
    assert run.skipped == {"codex": "usage limit"}


def test_progress_lines_from_a_lane_name_the_piece_and_the_finding(git_repo, calls, capsys):
    calls(lambda peer, piece, second: review("changes_requested", "[blocking] src/mod2.py: wrong sign")
          if piece == 2 and not second else review())
    judging.judge(reviewing.Run(), load(git_repo, 4), ["codex"], subject(),
                  prove=lambda item: progress.say("proof: running the test command"))
    err = capsys.readouterr().err
    assert "piece 2, finding 1: proving blocking finding 1 of 1\n" in err
    assert "piece 2, finding 1: proof: running the test command\n" in err


def test_ctrl_c_stops_every_lane_and_the_commands_they_started(git_repo, calls, monkeypatch):
    calls(lambda peer, piece, second: review())
    started, nap = threading.Event(), f"30.{os.getpid()}"  # a length no other command on the machine uses

    def ask_review(run, reviewers, instructions, content, author, where=""):
        started.set()
        proc.run(["sleep", nap])
        return reviewing.Review("codex", None, "approve", "s", [], 1.0, [])
    monkeypatch.setattr(reviewing, "ask_review", ask_review)
    main = threading.main_thread().ident

    def interrupt():
        started.wait(5)
        time.sleep(0.3)
        signal.pthread_kill(main, signal.SIGINT)
    threading.Thread(target=interrupt, daemon=True).start()
    began = time.monotonic()
    with pytest.raises(KeyboardInterrupt):
        judging.judge(reviewing.Run(), load(git_repo, 4), ["codex"], subject())
    assert time.monotonic() - began < 10, "the sleeps were stopped, not waited out"
    assert subprocess.run(["pgrep", "-f", f"^sleep {nap}$"], capture_output=True).stdout == b""
    assert proc.run(["true"]).ok, "the next command runs: nothing is left halted"


def test_a_halt_stops_the_running_commands_and_starts_none_until_it_is_lifted():
    done = []
    thread = threading.Thread(target=lambda: done.append(proc.run(["sleep", "30"])))
    thread.start()
    time.sleep(0.3)
    proc.halt()
    try:
        thread.join(5)
        assert done and not done[0].ok and proc.run(["true"]).code == 130
    finally:
        proc.resume()
    assert proc.run(["true"]).ok


@pytest.fixture
def prover(git_repo, fake_router, monkeypatch):
    """A Prover on a head whose tests pass, and a router whose model writes a test that fails there."""
    monkeypatch.setenv("CMEM_PUSH_ROUTER", str(Path(__file__).resolve().parents[1] / "fakes" / "proving_router"))
    tests = "for t in tests/*.sh; do sh $t || exit 1; done"
    (git_repo.path / ".cmem-push.json").write_text(json.dumps({"commands": {"test": tests}}))
    sha = git_repo.commit("tests/base.sh", "exit 0\n")
    fake_router.set(entry=SERVED, files={"tests/new.sh": "echo FAILED; exit 1\n"})
    return lambda: proving.Prover(reviewing.Run(), config.load(git_repo.path), git_repo.path, "acme/widget", 7, sha)


def finding(n=0):
    return judging.Item("blocking", f"app.txt:1 no tenant filter, case {n}", reviewer="codex", round=1)


def test_proofs_from_several_lanes_use_their_own_work_trees_and_folders_and_leave_none(git_repo, fake_router,
                                                                                         prover, monkeypatch):
    without, real = [], proving.Prover._without

    def counted(self, *args):
        without.append(threading.get_ident())
        time.sleep(0.3)  # a second lane reaching this point now would run it again
        return real(self, *args)
    monkeypatch.setattr(proving.Prover, "_without", counted)
    items, gate = [finding(n) for n in range(4)], threading.Barrier(4)
    with prover() as proof:
        def lane(item):
            gate.wait()
            proof.prove(item)
        threads = [threading.Thread(target=lane, args=(item,)) for item in items]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    assert [item.state for item in items] == ["confirmed"] * 4, [item.why for item in items]
    assert len(without) == 1, "whether the head is red without the new test is asked once"
    trees = {call["cwd"] for call in fake_router.calls()}
    assert len(trees) == 4, "four proofs at once, four work trees"
    assert not any(Path(tree).exists() for tree in trees), "every work tree is removed on exit"
    assert len(git_repo.git("worktree", "list").splitlines()) == 1
    kept = sorted(Path(item.test).parent.parent.name for item in items)
    assert kept == ["1", "2", "3", "4"], "each kept test has its own folder"


def test_a_proof_tree_is_removed_on_exit_after_an_error_too(git_repo, fake_router, prover, monkeypatch):
    def broke(*args):
        raise RuntimeError("broke")
    monkeypatch.setattr(proving.Prover, "_failed", broke)
    with pytest.raises(RuntimeError, match="broke"), prover() as proof:
        proof.prove(finding())
    tree, = {call["cwd"] for call in fake_router.calls()}
    assert not Path(tree).exists() and len(git_repo.git("worktree", "list").splitlines()) == 1


@pytest.mark.parametrize("lanes, rule", [(0, "must be 1 or more"), (-2, "must be 1 or more"),
                                         ("four", "must be a whole number"), (2.5, "must be a whole number")])
def test_lanes_must_be_a_whole_number_of_1_or_more(git_repo, lanes, rule):
    (git_repo.path / ".cmem-push.json").write_text(json.dumps({"review": {"lanes": lanes}}))
    with pytest.raises(config.ConfigError) as caught:
        config.load(git_repo.path)
    assert caught.value.exit_code == 2 and '"review.lanes"' in str(caught.value) and rule in str(caught.value)


def test_lanes_default_to_four(git_repo):
    assert config.load(git_repo.path).review.lanes == 4
