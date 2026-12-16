"""judging.py: a piece that passed with this same diff on an earlier head is not sent again."""
import pytest

from cmem_push import config, judging, ledger, pieces, remembered, reviewing
from fakes.model_fakes import APPROVE, fake_jury  # noqa: F401


def file_diff(name, lines=30):
    body = "".join(f"+{name} line {n} {'x' * 40}\n" for n in range(lines))
    return f"diff --git a/{name} b/{name}\nnew file mode 100644\n--- /dev/null\n+++ b/{name}\n@@ -0,0 +1,{lines} @@\n{body}"


NAMES = ["src/alpha.py", "src/beta.py", "src/gamma.py"]
DIFF = "".join(file_diff(name) for name in NAMES)


@pytest.fixture
def cfg(git_repo):
    (git_repo.path / ".cmem-push.json").write_text(  # one lane: the scores are handed out in piece order
        '{"limits": {"diff_bytes": 5000, "piece_bytes": 2000}, "review": {"lanes": 1}}')
    return config.load(git_repo.path)


@pytest.fixture
def scores(monkeypatch):
    def use(*values):
        left = list(values)
        monkeypatch.setattr(reviewing, "merge_score", lambda run, evidence, into="staging": left.pop(0))
    return use


def digests():
    return [judging.digest(piece) for piece in pieces.cut(DIFF, 2000)]


def subject(passed):
    return judging.Subject(pr_text="Title: Big change", diff=DIFF, stat="3 files", checks="ci: success", names=NAMES,
                           passed=passed)


def test_pieces_that_passed_before_are_kept_and_only_the_rest_are_asked_about(cfg, fake_jury, scores):
    one, two, three = digests()
    fake_jury.set(chain=["codex"], peers={"codex": APPROVE})
    scores(0.9)
    run = reviewing.Run()
    outcome = judging.judge(run, cfg, ["codex"], subject({one: 0.85, three: 0.97, "0" * 16: 0.99}))
    assert (outcome.decision, outcome.score, outcome.pieces, outcome.reused) == ("pass", 0.85, 3, [1, 3])
    assert [part.index for part in outcome.rounds[0].parts] == [2]
    ask, = fake_jury.calls("ask_peer")
    assert ask["instructions"].startswith("SCOPE: this is piece 2 of 3") and "+src/beta.py line 0" in ask["content"]
    assert run.notes == ["pieces 1 and 3 of 3 passed with this same diff on an earlier head and were not sent again"]
    assert outcome.passes == {one: 0.85, two: 0.9, three: 0.97}, "what a later head may keep"


def test_what_passes_is_remembered_by_piece_even_when_the_pr_does_not_pass(cfg, fake_jury, scores):
    one, two, three = digests()
    fake_jury.set(chain=["codex"], peers={"codex": APPROVE})
    scores(0.9, 0.4, 0.95)
    outcome = judging.judge(reviewing.Run(), cfg, ["codex"], subject({}))
    assert (outcome.decision, outcome.reused, outcome.passes) == ("unsure", [], {one: 0.9, two: 0.0, three: 0.95})
    fake_jury.set(chain=["codex"], peers={"codex": {"verdict": "changes_requested", "summary": "s",
                                                    "findings": ["[blocking] wrong"]}})
    scores(0.9, 0.9, 0.9)
    assert judging.judge(reviewing.Run(), cfg, ["codex"], subject({})).passes == dict.fromkeys((one, two, three), 0.0)


def test_when_every_piece_passed_before_the_whole_diff_is_still_reviewed(cfg, fake_jury, scores):
    fake_jury.set(chain=["codex"], peers={"codex": APPROVE})
    scores(0.9, 0.9, 0.9)
    outcome = judging.judge(reviewing.Run(), cfg, ["codex"], subject(dict.fromkeys(digests(), 0.95)))
    assert (outcome.reused, len(fake_jury.calls("ask_peer"))) == ([], 3), "a verdict needs at least one review"


def test_a_score_under_the_threshold_is_never_kept(cfg, fake_jury, scores):
    one, _, _ = digests()
    fake_jury.set(chain=["codex"], peers={"codex": APPROVE})
    scores(0.9, 0.9, 0.9)
    outcome = judging.judge(reviewing.Run(), cfg, ["codex"], subject({one: 0.5}))
    assert outcome.reused == [] and len(fake_jury.calls("ask_peer")) == 3


def test_two_pieces_with_the_same_change_are_remembered_only_when_both_passed(git_repo, fake_jury, scores):
    hunk = "".join(f"+repeated {'x' * 60}\n" for _ in range(20))
    diff = ("diff --git a/app.py b/app.py\nindex 1111111..2222222 100644\n--- a/app.py\n+++ b/app.py\n"
            f"@@ -1,0 +2,20 @@\n{hunk}@@ -90,0 +111,20 @@\n{hunk}")
    (git_repo.path / ".cmem-push.json").write_text(
        '{"limits": {"diff_bytes": 2000, "piece_bytes": 1700}, "review": {"lanes": 1}}')
    fake_jury.set(chain=["codex"], peers={"codex": APPROVE})
    scores(0.9, 0.4)
    outcome = judging.judge(reviewing.Run(), config.load(git_repo.path), ["codex"],
                            judging.Subject(pr_text="T", diff=diff, names=["app.py"]))
    assert (outcome.pieces, list(outcome.passes.values())) == (2, [0.0]), "the second one, at another place in the file, did not pass"


def test_a_pass_is_forgotten_when_the_same_piece_failed_later(sandbox):
    for pieces_then in ({"a" * 16: 0.9, "b" * 16: 0.9}, {"a" * 16: 0.0}):
        ledger.record_run("review", "acme/widget", "b", "a" * 40, "2026-01-01T00:00:00+00:00", 1, "ok", {"pulls": [
            {"repo": "acme/widget", "pr": 7, "pieces": pieces_then}]})
    assert remembered.piece_passes("acme/widget", 7) == {"a" * 16: 0.0, "b" * 16: 0.9}


def test_combined_passes_and_pull_request_passes_are_never_read_as_each_other(sandbox):
    ledger.record_run("review", "acme/widget", "b", "a" * 40, "2026-01-01T00:00:00+00:00", 1, "ok", {"pulls": [
        {"repo": "acme/widget", "pr": 7, "pieces": {"a" * 16: 0.9}}]})
    ledger.record_run("preflight", "acme/widget", "b", "a" * 40, "2026-01-01T00:00:00+00:00", 1, "failed",
                      {"review": True, "piece_passes": {"b" * 16: 0.9, "c" * 16: 0.0}})
    ledger.record_run("preflight", "acme/other", "b", "a" * 40, "2026-01-01T00:00:00+00:00", 1, "ok",
                      {"review": True, "piece_passes": {"d" * 16: 0.9}})
    assert remembered.combined_passes("acme/widget") == {"b" * 16: 0.9, "c" * 16: 0.0}
    assert remembered.piece_passes("acme/widget", 7) == {"a" * 16: 0.9}
    assert remembered.piece_passes("acme/widget", "integration") == {}


def kept_run(command, repo, detail):
    ledger.record_run(command, repo, "b", "a" * 40, "2026-01-01T00:00:00+00:00", 1, "ok", detail)


def test_runs_of_other_repos_on_this_machine_push_nothing_of_this_one_out_of_reach(sandbox, monkeypatch):
    monkeypatch.setattr(remembered, "RUNS", 3)
    kept_run("review", "acme/widget", {"pulls": [{"repo": "acme/widget", "pr": 7, "sha": "a" * 40, "diff_hash": "d" * 16,
                                                  "reviewed": True, "blocking": True, "pieces": {"b" * 16: 0.9}}]})
    kept_run("preflight", "acme/widget", {"piece_passes": {"c" * 16: 0.9}})
    for _ in range(4):
        kept_run("review", "acme/other", {"pulls": [{"repo": "acme/other", "pr": 7, "pieces": {}}]})
        kept_run("preflight", "acme/other", {"piece_passes": {}})
    assert remembered.last("acme/widget", 7, "d" * 16)["blocking"], "or the blocked change gets a fresh review"
    assert remembered.piece_passes("acme/widget", 7) == {"b" * 16: 0.9}
    assert remembered.combined_passes("acme/widget") == {"c" * 16: 0.9}


def test_ten_days_of_hourly_runs_of_the_same_repo_push_no_verdict_out_of_reach(sandbox):
    kept_run("review", "acme/widget", {"pulls": [{"repo": "acme/widget", "pr": 7, "sha": "a" * 40, "diff_hash": "d" * 16,
                                                  "reviewed": True, "blocking": True}]})
    for _ in range(240):
        kept_run("review", "acme/widget", {"pulls": [{"repo": "acme/widget", "pr": 8}]})
    assert remembered.last("acme/widget", 7, "d" * 16)["blocking"]


def uneven(grow=None, by=0):
    """Ten files of 8 to 17 lines, in path order; grow names one that gets by more lines."""
    return "".join(file_diff(f"docs/f{at}.txt", 8 + at + (by if grow == at else 0)) for at in range(10))


def cut_digests(diff):
    return [judging.digest(piece) for piece in pieces.cut(diff, 2500)]


def test_an_edit_that_keeps_a_piece_under_its_limit_leaves_every_other_piece_as_it_was():
    """A piece starts where the one before it ran out of room, so an edit moves no boundary unless it
    fills or frees that room. Then only the edited piece is asked about again."""
    before, after = cut_digests(uneven()), cut_digests(uneven(grow=4, by=1))
    assert len(before) == len(after) > 3
    assert sum(one != two for one, two in zip(before, after)) == 1


def test_an_edit_that_moves_a_boundary_can_change_the_pieces_after_it():
    """The limit of carrying: a bigger edit pushes a file into the next piece, and the pieces after it are
    cut differently until a boundary falls where it fell before."""
    before, after = cut_digests(uneven()), cut_digests(uneven(grow=0, by=20))
    assert after[0] not in before and after[1] not in before, "f2 moved from the first piece to the second"
    assert after[2:] == before[2:], "after that the cut meets the old boundaries again"


def test_a_reviewer_that_ran_out_of_time_on_one_piece_is_asked_last_about_the_next(cfg, fake_jury, scores):
    fake_jury.set(chain=["codex", "devin"], peers={"codex": {"fail": "codex timed out"}, "devin": APPROVE})
    scores(0.9, 0.9, 0.9)
    outcome = judging.judge(reviewing.Run(), cfg, ["codex", "devin"], subject({}))
    assert outcome.decision == "pass"
    assert [call["peer"] for call in fake_jury.calls("ask_peer")] == ["codex", "devin", "devin", "devin"]
