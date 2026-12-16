"""End to end: `cmem-push review` parks a pull request that is out of tries, and leaves a parked one alone."""
import json

from cmem_push import records
from fakes.model_fakes import APPROVE, CHANGES, fake_jev, fake_jury  # noqa: F401
from fakes.review_fakes import scene  # noqa: F401

PARKED = [{"name": "parked"}]


def review(run_cli, scene, *more):
    code, out, err = run_cli("review", "7", "--repo", scene.repo.path, "--json", *more)
    return code, json.loads(out), err


def gh_parks(scene):
    scene.gh.rule(r"^label create ", "")
    scene.gh.rule(r"^pr edit ", "")


def as_github_has_it(scene, sha):
    """Give the fake gh the statuses the command set on sha, newest first."""
    scene.gh.rule(rf"^api repos/acme/widget/commits/{sha}/statuses", [
        {"context": "cmem-push/review", "state": s["state"], "description": s["description"], "creator": {"login": "octo"}}
        for s in reversed(scene.statuses()) if s["sha"] == sha], first=True)


def test_a_score_that_never_settles_parks_the_pr_with_one_comment(run_cli, scene, fake_jury, fake_jev):
    gh_parks(scene)
    sha = scene.head()
    fake_jury.set(chain=["codex", "devin", "grok"], peers={"codex": APPROVE, "devin": APPROVE, "grok": APPROVE})
    fake_jev.set(answers={"safe_to_merge": {"noul": 0.6}, "reviewer": {
        "choice": "codex", "confidence": 0.9, "probabilities": {"codex": 0.9, "devin": 0.05, "grok": 0.05}}})
    code, data, err = review(run_cli, scene)
    assert (code, data["outcome"], data["parked"]) == (1, "unsure", "the score stayed under 0.8 after 3 rounds"), err
    status, = scene.statuses()
    assert status["state"] == "failure" and status["description"].startswith("parked: the score stayed under 0.8")
    assert [c["argv"][-2:] for c in scene.gh.calls(r"^pr edit ")] == [["--add-label", "parked"]]
    comments = scene.comments()
    assert len(comments) == 1, "one comment, and no hosted review is asked for on a parked pull request"
    assert comments[0].startswith("## cmem-push review: parked") and "### Parked" in comments[0]
    assert "No blocking finding is open: the merge score did not reach the threshold." in comments[0]
    last = records.last_pr_action("acme/widget", 7)
    assert (last["action"], last["sha"], last["note"]) == ("blocked", sha, "parked: the score stayed under 0.8 after 3 rounds")
    assert "parked: the score stayed under 0.8 after 3 rounds" in err


def test_the_head_limit_parks_a_pr_and_a_parked_pr_is_left_alone_until_the_label_goes(run_cli, scene, fake_jury, fake_jev):
    gh_parks(scene)
    (scene.repo.path / ".cmem-push.json").write_text(json.dumps({"review": {"max_heads": 2}}))
    fake_jury.set(chain=["codex"], peers={"codex": CHANGES})
    fake_jev.set(answers={"safe_to_merge": {"noul": 0.3}})
    first = scene.head("app.py", "one\n")
    code, data, err = review(run_cli, scene)
    assert (code, data["outcome"], data["parked"], data["heads"]) == (1, "fail", "", [first]), err
    still_open = {f"f{found['id']}": {"noul": 0.1} for found in data["findings"]}
    fake_jev.set(answers={"safe_to_merge": {"noul": 0.3}, **still_open})
    second = scene.head("app.py", "two\n")
    code, data, err = review(run_cli, scene)
    assert (code, data["heads"]) == (1, [first, second]), err
    assert data["parked"] == "2 heads of this pull request were reviewed and none passed (review.max_heads is 2)"
    assert f"- Heads reviewed: {first[:7]}, {second[:7]}." in scene.comments()[-1]
    asked = len(fake_jury.calls("ask_peer"))

    scene.at(labels=PARKED, push=False)
    as_github_has_it(scene, second)
    code, data, err = review(run_cli, scene)
    assert (code, data["already"], len(fake_jury.calls("ask_peer"))) == (1, True, asked), "parked: nobody is asked"
    assert "is parked" in data["reason"] and "remove the label `parked` or push a new commit" in data["reason"]

    scene.at(labels=[], push=False)
    as_github_has_it(scene, second)
    fake_jury.set(chain=["codex"], peers={"codex": APPROVE})
    fake_jev.set(answers={"safe_to_merge": {"noul": 0.9}, **still_open})
    code, data, err = review(run_cli, scene)
    assert (code, data["outcome"], data["heads"], data["already"]) == (0, "pass", [second], False), err
    assert "The label `parked` was removed, so this head is reviewed again." in data["notes"]


def test_a_new_commit_on_a_parked_pr_is_reviewed_and_a_pass_takes_the_label_off(run_cli, scene, fake_jury, fake_jev):
    gh_parks(scene)
    old = scene.head("app.py", "one\n")
    records.add_review("acme/widget", 7, old, "codex", findings=[])
    records.add_pr_action("acme/widget", 7, old, "blocked", verdict="parked", note="parked: out of heads")
    new = scene.head("app.py", "two\n", labels=PARKED)
    fake_jury.set(chain=["codex"], peers={"codex": APPROVE})
    fake_jev.set(answers={"safe_to_merge": {"noul": 0.9}})
    code, data, err = review(run_cli, scene)
    assert (code, data["outcome"], data["heads"]) == (0, "pass", [new]), err
    assert [c["argv"][-2:] for c in scene.gh.calls(r"^pr edit ")] == [["--remove-label", "parked"]]
    assert "A new commit arrived on a parked pull request, so it is back in the queue." in data["notes"]


def test_no_publish_says_it_would_park_and_changes_nothing(run_cli, scene, fake_jury, fake_jev):
    scene.head()
    fake_jury.set(chain=["codex"], peers={"codex": APPROVE})
    fake_jev.set(answers={"safe_to_merge": {"noul": 0.6}})
    code, data, err = review(run_cli, scene, "--no-publish")
    assert (code, data["outcome"], data["published"]) == (1, "unsure", False), err
    assert data["parked"] == "the score was 0.60 after round 1 and no other reviewer is left to ask"
    assert scene.gh.calls(r"^pr edit |^label create ") == [] and records.last_pr_action("acme/widget", 7) is None


SILENT = {"codex": {"fail": "codex timed out after 200s"}, "devin": {"none": True}}


def test_a_head_nobody_answers_on_is_parked_after_max_silent_runs_and_a_new_head_starts_again(
        run_cli, scene, fake_jury, fake_jev):
    gh_parks(scene)
    fake_jury.set(chain=["codex", "devin"], peers=SILENT)
    fake_jev.set(answers={"reviewer": {"choice": "needs_review", "confidence": 0.3, "probabilities": {}}})
    sha = scene.head()
    for _ in range(2):
        code, data, err = review(run_cli, scene)
        assert code == 3 and "no reviewer answered" in data["error"] and scene.statuses() == [], err
    code, data, err = review(run_cli, scene)
    assert (code, data["outcome"], data["parked"]) == (1, "unsure", "no reviewer answered 3 runs in a row"), err
    status, = scene.statuses()
    assert (status["sha"], status["state"], status["description"].split(" diff:")[0]) == (
        sha, "failure", "parked: no reviewer answered 3 runs in a row")
    assert [c["argv"][-2:] for c in scene.gh.calls(r"^pr edit ")] == [["--add-label", "parked"]]
    last = records.last_pr_action("acme/widget", 7)
    assert (last["action"], last["sha"], last["note"]) == ("blocked", sha, "parked: no reviewer answered 3 runs in a row")
    assert "No reviewer gave an answer on this head" in scene.comments()[0]

    scene.head("app.py", "two\n")
    code, data, err = review(run_cli, scene)
    assert code == 3 and "no reviewer answered" in data["error"], "a new head starts the count again"


def test_a_run_that_got_an_answer_breaks_the_silent_count(run_cli, scene, fake_jury, fake_jev):
    gh_parks(scene)
    (scene.repo.path / ".cmem-push.json").write_text(json.dumps({"review": {"max_silent_runs": 2}}))
    scene.head()
    fake_jury.set(chain=["codex", "devin"], peers=SILENT)
    fake_jev.set(answers={"reviewer": {"choice": "needs_review", "confidence": 0.3, "probabilities": {}}})
    assert review(run_cli, scene)[0] == 3
    fake_jury.set(chain=["codex"], peers={"codex": APPROVE})
    fake_jev.set(mode="rpc_error")  # an answer, then no score: blocked, but somebody answered
    assert review(run_cli, scene)[0] == 3
    fake_jury.set(chain=["codex", "devin"], peers=SILENT)
    fake_jev.set(answers={"reviewer": {"choice": "needs_review", "confidence": 0.3, "probabilities": {}}})
    code, data, err = review(run_cli, scene)
    assert code == 3 and scene.statuses() == [], err
