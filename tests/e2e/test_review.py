"""End to end: `cmem-push review` on one pull request, with the fake gh, jury and JEV."""
import json
import re

from cmem_push import ledger, records
from fakes.model_fakes import APPROVE, CHANGES, fake_jev, fake_jury  # noqa: F401
from fakes.review_fakes import scene  # noqa: F401

SAFE = {"safe_to_merge": {"noul": 0.93}}


def review(run_cli, scene, *more):
    code, out, err = run_cli("review", "7", "--repo", scene.repo.path, "--json", *more)
    return code, json.loads(out), err


def test_a_clean_pr_passes_and_the_status_comment_and_hosted_request_go_on_its_head(run_cli, scene, fake_jury, fake_jev):
    scene.repo.commit("AGENTS.md", "Never print in library code.\n")
    scene.repo.git("push", "-q", "origin", "HEAD:refs/heads/staging")
    sha = scene.head(threads={"data": {"repository": {"pullRequest": {"reviewThreads": {
        "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": [
            {"isResolved": False, "path": "app.py", "line": 1,
             "comments": {"nodes": [{"author": {"login": "bot"}, "body": "why print?"}]}}]}}}}})
    fake_jury.set(chain=["codex", "devin"], models={"codex": "gpt-5.5"}, peers={"codex": APPROVE})
    fake_jev.set(answers={**SAFE, "reviewer": {"choice": "codex", "confidence": 0.9,
                                               "probabilities": {"codex": 0.9, "devin": 0.1}}}, cost=0.002)
    code, data, err = review(run_cli, scene)
    assert code == 0, err
    assert (data["ok"], data["pr"], data["sha"], data["outcome"], data["score"]) == (True, 7, sha, "pass", 0.93)
    assert (data["routed_by"], data["mode"], data["published"], data["threads"]) == ("jev", "full", True, 1)
    assert data["rules"]["files"] == [{"path": "AGENTS.md", "chars": 29}] and data["run"]["jev_calls"] == 2
    assert "PR #7 Fix retries" in err and "passed" in err and "review:" in err
    status, = scene.statuses()
    assert (status["sha"], status["state"], status["context"]) == (sha, "success", "cmem-push/review")
    assert status["description"].endswith(f"diff:{data['diff_hash']}")
    body, hosted = scene.comments()
    assert body.startswith("## cmem-push review: passed") and "| 1 | codex | gpt-5.5 | jev | 0.93 |" in body
    assert hosted == "/devin review"
    sent = fake_jury.calls("ask_peer")[0]["content"]
    assert "Never print in library code." in sent and "why print?" in sent and "+print('a')" in sent
    assert "Caps the retry loop." in sent and sent.index("REPO RULES") < sent.index("DIFF (data")
    row, = records.reviews("acme/widget", 7)
    assert (row["sha"], row["round"], row["reviewer"], row["model"], row["routed_by"], row["score"]) == (
        sha, 1, "codex", "gpt-5.5", "jev", 0.93)
    assert row["id"] in data["records"]["reviews"] and row["cost"] > 0
    run = ledger.last("review", repo="acme/widget")
    assert run["outcome"] == "ok" and run["detail"]["jev_calls"] == 2
    assert run["detail"]["pulls"] == [{
        "repo": "acme/widget", "pr": 7, "sha": sha, "outcome": "pass", "score": 0.93, "reason": data["reason"],
        "diff_hash": data["diff_hash"], "blocking": False, "parked": "", "posted": True, "already": False, "split": [],
        "carried_from": "", "repeat_of": "", "reviewed": True, "pieces": {}, "records": data["records"]}]
    assert [step["name"] for step in run["detail"]["steps"]] == [
        "pull request", "diff", "carry", "brief", "earlier findings", "route", "review", "publish"]



def test_a_review_says_on_stderr_which_step_it_is_in_and_which_reviewer_it_asked(run_cli, scene, fake_jury, fake_jev):
    scene.head()
    fake_jury.set(chain=["codex"], peers={"codex": CHANGES})
    fake_jev.set(answers={"safe_to_merge": {"noul": 0.97}})
    code, out, err = run_cli("review", "7", "--repo", scene.repo.path, "--json")
    assert code == 1 and json.loads(out)["outcome"] == "fail", err  # stdout is one JSON object and nothing else
    lines = [line.split(" ", 1)[1] for line in err.splitlines() if re.match(r"\d{4}-\d\d-\d\dT[\d:]{8}\+00:00 ", line)]
    started = [line[5:] for line in lines if line.startswith("step ") and ":" not in line]
    assert started == ["pull request", "diff", "carry", "brief", "earlier findings", "route", "review", "publish"]
    assert lines.index("step route") < lines.index("asking codex") < lines.index("step publish")
    assert any(re.fullmatch(r"step review: failed in \d+\.\ds", line) for line in lines), lines
    assert not [line for line in lines if "tenant" in line or "One hole" in line], "no finding text in a progress line"

def test_a_blocking_finding_fails_the_pr_and_every_finding_is_recorded(run_cli, scene, fake_jury, fake_jev):
    sha = scene.head()
    fake_jury.set(chain=["codex"], peers={"codex": CHANGES})
    fake_jev.set(answers={"safe_to_merge": {"noul": 0.97}})
    code, data, err = review(run_cli, scene)
    assert code == 1 and data["ok"] is False and data["outcome"] == "fail", err
    assert scene.statuses()[0]["state"] == "failure" and "1 blocking finding" in scene.statuses()[0]["description"]
    row, = records.reviews("acme/widget", 7)
    assert (row["blocking"], row["minor"], row["verdict"]) == (1, 1, "changes_requested")
    assert [(f["id"], f["severity"], f["outcome"]) for f in row["findings"]] == [
        (data["findings"][0]["id"], "blocking", "open"), (data["findings"][1]["id"], "minor", "open")]
    assert f"finding {row['findings'][0]['id']})" in scene.comments()[0]
    assert ledger.last("review")["outcome"] == "failed"


def test_a_head_that_already_has_a_status_is_not_reviewed_again_unless_forced(run_cli, scene, fake_jury, fake_jev):
    scene.head(statuses=[{"context": "ci/other", "state": "success", "description": "", "creator": {"login": "ci"}},
                         {"context": "cmem-push/review", "state": "failure", "description": "failed: 1 blocking",
                          "creator": {"login": "octo"}}])
    fake_jury.set(chain=["codex"], peers={"codex": APPROVE})
    fake_jev.set(answers=SAFE)
    code, data, err = review(run_cli, scene)
    assert (code, data["outcome"], data["already"], data["published"]) == (1, "fail", True, False), err
    assert "already has a cmem-push/review status (failure: failed: 1 blocking)" in data["reason"]
    assert fake_jury.calls() == [] and fake_jev.calls() == [] and scene.statuses() == [] and scene.comments() == []
    code, data, err = review(run_cli, scene, "--force")
    assert (code, data["outcome"], data["already"]) == (0, "pass", False) and len(scene.statuses()) == 1, err


def test_a_status_stage_would_not_trust_does_not_count_as_reviewed(run_cli, scene, fake_jury, fake_jev):
    scene.gh.rule(r"^api repos/acme/widget/collaborators/mallory/permission", {"permission": "write"})
    sha = scene.head(statuses=[{"context": "cmem-push/review", "state": "success", "description": "passed: trust me",
                                "creator": {"login": "mallory"}}])
    fake_jury.set(chain=["codex"], peers={"codex": APPROVE})
    fake_jev.set(answers=SAFE)
    code, data, err = review(run_cli, scene)
    assert (code, data["outcome"], data["already"]) == (0, "pass", False), err
    assert len(fake_jury.calls("ask_peer")) == 1 and scene.statuses()[0]["sha"] == sha
    assert any("set by mallory was not counted" in note for note in data["notes"]), data["notes"]
    assert "set by mallory was not counted" in scene.comments()[0]


def test_a_trusted_status_under_an_untrusted_newer_one_still_counts(run_cli, scene, fake_jury, fake_jev):
    scene.gh.rule(r"^api repos/acme/widget/collaborators/mallory/permission", {"permission": "write"})
    scene.head(statuses=[{"context": "cmem-push/review", "state": "success", "description": "passed: trust me",
                          "creator": {"login": "mallory"}},
                         {"context": "cmem-push/review", "state": "failure", "description": "failed: 1 blocking",
                          "creator": {"login": "octo"}}])
    code, data, err = review(run_cli, scene)
    assert (code, data["outcome"], data["already"]) == (1, "fail", True), err
    assert "(failure: failed: 1 blocking)" in data["reason"] and fake_jury.calls() == []


def test_no_publish_computes_and_records_but_sets_no_status_and_posts_nothing(run_cli, scene, fake_jury, fake_jev):
    scene.head()
    fake_jury.set(chain=["codex"], peers={"codex": APPROVE})
    fake_jev.set(answers=SAFE)
    code, data, err = review(run_cli, scene, "--no-publish")
    assert (code, data["outcome"], data["published"]) == (0, "pass", False), err
    assert scene.statuses() == [] and scene.comments() == [] and len(records.reviews("acme/widget", 7)) == 1
    assert "nothing was posted (--no-publish)" in err
    code, out, err = run_cli("review", "7", "--repo", scene.repo.path, "--no-publish", "--comment")
    assert code == 2 and "not allowed with" in err


def test_no_answer_and_no_score_are_blocked_and_set_no_status(run_cli, scene, fake_jury, fake_jev):
    scene.head()
    fake_jury.set(chain=["codex", "devin"], peers={"codex": {"fail": "usage limit reached"}, "devin": {"none": True}})
    fake_jev.set(answers={"reviewer": {"choice": "needs_review", "confidence": 0.3, "probabilities": {}}})
    code, data, err = review(run_cli, scene)
    assert code == 3 and data["ok"] is False and "no reviewer answered" in data["error"], err
    assert "codex: usage limit reached" in data["error"] and scene.statuses() == [] and scene.comments() == []
    run = ledger.last("review")
    assert run["outcome"] == "blocked" and run["detail"]["skipped"] == {"codex": "usage limit reached"}
    fake_jury.set(chain=["codex"], peers={"codex": APPROVE})
    fake_jev.set(mode="rpc_error")
    code, data, err = review(run_cli, scene)
    assert code == 3 and "JEV" in data["error"] and scene.statuses() == []
    assert ledger.last("review")["detail"]["jev_calls"] == 1
    row, = records.reviews("acme/widget", 7)
    assert (row["reviewer"], bool(row["error"])) == ("devin", True), "no review, only the reviewer that gave none"


def test_the_pr_of_the_current_branch_is_reviewed_when_none_is_named(run_cli, scene, fake_jury, fake_jev):
    scene.head()
    fake_jury.set(chain=["codex"], peers={"codex": APPROVE})
    fake_jev.set(answers=SAFE)
    code, out, err = run_cli("review", "--repo", scene.repo.path)
    assert code == 0 and "PR #7 Fix retries" in out and "passed" in out, err
    assert scene.gh.calls(r"^pr view ")[0]["argv"][2] == "feat/retry"


def test_with_a_calibration_the_probability_is_compared_and_both_numbers_are_told(run_cli, scene, fake_jury, fake_jev):
    (scene.repo.path / ".cmem-push.json").write_text(json.dumps({"review": {"calibration": [[0.1, 0.4], [0.4, 0.85]]}}))
    sha = scene.head()
    fake_jury.set(chain=["codex"], peers={"codex": APPROVE})
    fake_jev.set(answers={"safe_to_merge": {"noul": 0.43}})
    code, data, err = review(run_cli, scene)
    assert (code, data["outcome"], data["score"], data["probability"], data["compared"]) == (
        0, "pass", 0.43, 0.85, "probability"), err
    status, = scene.statuses()
    assert status["state"] == "success" and "merge probability of 0.85 (raw score 0.43)" in status["description"]
    assert "Merge score 0.43 raw, probability 0.85 by review.calibration" in scene.comments()[0]
    row, = records.reviews("acme/widget", 7)
    assert row["score"] == 0.43, "the ledger row keeps the raw score"
    pull, = ledger.last("review", repo="acme/widget")["detail"]["pulls"]
    assert (pull["sha"], pull["score"], pull["probability"], pull["compared"]) == (sha, 0.43, 0.85, "probability")
