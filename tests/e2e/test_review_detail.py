"""End to end: what a review run leaves in its ledger row for `bench` and `policy` to read."""
import json

import pytest

from cmem_push import ledger, parking, records
from fakes.model_fakes import APPROVE, CHANGES, fake_jev, fake_jury  # noqa: F401
from fakes.review_fakes import scene  # noqa: F401


@pytest.fixture
def ran(run_cli, scene, fake_jury, fake_jev, monkeypatch):
    """Run review and return its exit code and the detail of its ledger row."""
    for name in ("CMEM_PUSH_SCHEDULED", "GITHUB_EVENT_NAME"):
        monkeypatch.delenv(name, raising=False)
    fake_jury.set(chain=["codex"], peers={"codex": APPROVE})
    fake_jev.set(cost=0.002, answers={"safe_to_merge": {"noul": 0.9}, "reviewer": {
        "choice": "codex", "confidence": 0.95, "probabilities": {"codex": 0.95, "devin": 0.05}}})

    def run(*argv):
        code, out, err = run_cli("review", *argv, "--repo", scene.repo.path, "--json")
        return code, ledger.recent_runs(1, command="review")[0]["detail"], err
    return run


def test_the_row_says_how_the_run_was_started_how_big_the_diff_was_and_what_the_models_cost(ran, scene, monkeypatch):
    scene.head()
    code, detail, err = ran("7")
    assert code == 0, err
    assert (detail["scheduled"], detail["dry_run"], detail["nothing_to_do"]) == (False, False, False)
    size = len(scene.repo.git("diff", "origin/staging", "HEAD", "--src-prefix=a/", "--dst-prefix=b/")) + 1
    assert detail["diff_bytes"] == size and detail["diff_sizes"] == {"7": size}
    assert (detail["jev_calls"], detail["jev_cost"], detail["skipped"], detail["timed_out"], detail["notes"]) == (
        1, 0.002, {}, [], [])
    assert "run" not in detail, "one place for each fact"
    for name, value in (("CMEM_PUSH_SCHEDULED", "1"), ("GITHUB_EVENT_NAME", "schedule")):
        with monkeypatch.context() as there:
            there.setenv(name, value)
            _, detail, _ = ran("7", "--no-publish")
            assert (detail["scheduled"], detail["dry_run"], detail["nothing_to_do"]) == (True, True, True)
            assert "diff_bytes" not in detail, "nobody read a diff"


def test_a_queue_with_nothing_left_to_review_had_nothing_to_do(ran, scene, fake_jury):
    scene.head()
    scene.gh.rule(r"^pr list ", [])
    assert ran("--all")[1]["nothing_to_do"] is True
    scene.gh.rule(r"^pr list ", [{"number": 7, "isDraft": False, "title": "Fix retries"}], first=True)
    fake_jury.set(chain=["codex"], peers={"codex": CHANGES})
    assert ran("--all", "--no-publish")[1]["nothing_to_do"] is False
    assert ran("--all", "--no-publish")[1]["nothing_to_do"] is True, "its verdict is known already"
    _, detail, _ = ran("--all")
    assert detail["nothing_to_do"] is False and len(scene.statuses()) == 1, "the verdict was still to be posted"


def test_a_run_that_could_not_review_had_something_to_do_and_still_says_how_big_the_diff_was(ran, scene, fake_jury):
    scene.head()
    fake_jury.set(chain=["codex"], peers={"codex": {"fail": "usage limit reached"}})
    code, detail, err = ran("7")
    assert (code, detail["nothing_to_do"], detail["skipped"]) == (3, False, {"codex": "usage limit reached"}), err
    assert detail["diff_bytes"] > 0


def test_a_reviewer_that_ran_out_of_time_leaves_a_row_with_an_error_and_no_review(ran, scene, fake_jury):
    sha = scene.head()
    slow = {"fail": "codex timed out after 200s"}
    fake_jury.set(chain=["codex", "devin"], peers={"codex": slow, "devin": APPROVE}, models={"codex": "gpt-5.5"})
    code, detail, err = ran("7")
    assert code == 0 and detail["timed_out"] == ["codex"], err
    missed, answered = records.reviews("acme/widget", 7)
    assert (missed["reviewer"], missed["model"], missed["round"], missed["sha"], missed["findings"]) == (
        "codex", "gpt-5.5", 1, sha, [])
    assert missed["error"] == "timed out: codex timed out after 200s" and missed["score"] is None
    assert (answered["reviewer"], answered["error"], answered["score"]) == ("devin", "", 0.9)
    assert detail["reviews"] == [missed["id"], answered["id"]]


def test_a_head_nobody_answered_on_keeps_the_errors_and_does_not_count_as_reviewed(ran, scene, fake_jury):
    sha = scene.head()
    fake_jury.set(chain=["codex", "devin"], peers={"codex": {"fail": "codex timed out"}, "devin": {"none": True}})
    code, detail, err = ran("7")
    assert code == 3 and detail["timed_out"], err
    rows = records.reviews("acme/widget", 7)
    assert {(row["reviewer"], "timed out" in row["error"]) for row in rows} == {("codex", True), ("devin", False)}
    assert all(row["error"] for row in rows) and detail["reviews"] == [row["id"] for row in rows]
    assert parking.heads("acme/widget", 7, "b" * 40) == ["b" * 40], "nobody reviewed the first head"
    assert scene.statuses() == [] and sha
