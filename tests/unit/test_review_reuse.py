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
    (git_repo.path / ".cmem-push.json").write_text('{"limits": {"diff_bytes": 5000, "piece_bytes": 2000}}')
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
    (git_repo.path / ".cmem-push.json").write_text('{"limits": {"diff_bytes": 2000, "piece_bytes": 1700}}')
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


def test_a_reviewer_that_ran_out_of_time_on_one_piece_is_asked_last_about_the_next(cfg, fake_jury, scores):
    fake_jury.set(chain=["codex", "devin"], peers={"codex": {"fail": "codex timed out"}, "devin": APPROVE})
    scores(0.9, 0.9, 0.9)
    outcome = judging.judge(reviewing.Run(), cfg, ["codex", "devin"], subject({}))
    assert outcome.decision == "pass"
    assert [call["peer"] for call in fake_jury.calls("ask_peer")] == ["codex", "devin", "devin", "devin"]
