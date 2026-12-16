"""verdicts.py: the result of one PR's review, its status line, its comment, and publishing them."""
import json

from cmem_push import judging, reviewing, verdicts

SHA = "a" * 40


def review(reviewer="codex", model="gpt-5.5", findings=()):
    return reviewing.Review(reviewer, model, "changes_requested" if findings else "approve", "Summary.",
                            list(findings), 12.5, [{"peer": reviewer, "model": model, "outcome": "answered",
                                                    "reason": "", "seconds": 12.5}])


def result(**more):
    items = [judging.Item("blocking", "app.py:7 no tenant filter", reviewer="codex", round=1, id=4),
             judging.Item("minor", "the loop never ends", flagged=True, reviewer="codex", round=1, id=5)]
    rounds = [judging.Round(1, [judging.Part(review(), 0.41, items)])]
    base = dict(number=7, url="https://example.test/pr/7", sha=SHA, title="Fix retries", outcome="fail",
                reason="1 blocking finding in round 1", rounds=rounds, threshold=0.8, routed_by="jev",
                diff_hash="0123456789abcdef", base="staging")
    return verdicts.Result(**{**base, **more})


def test_the_diff_hash_is_short_stable_and_changes_with_any_byte():
    one = verdicts.diff_hash("diff --git a/x b/x\n+a\n")
    assert one == verdicts.diff_hash("diff --git a/x b/x\n+a\n") and len(one) == 16 and int(one, 16) >= 0
    assert one != verdicts.diff_hash("diff --git a/x b/x\n+b\n")
    assert verdicts.diff_hash("caf\udce9") != verdicts.diff_hash("caf?")  # bytes git gave that are not UTF-8


def test_the_status_line_fits_github_and_always_ends_with_the_hash():
    line = verdicts.describe(result(outcome="pass", reason="no blocking finding and a merge score of 0.93 in round 1"))
    assert line == "passed: no blocking finding and a merge score of 0.93 in round 1 diff:0123456789abcdef"
    long = verdicts.describe(result(reason="x" * 300))
    assert len(long) == 140 and long.startswith("failed: xxx") and long.endswith("... diff:0123456789abcdef")
    assert verdicts.read_hash(long) == "0123456789abcdef" == verdicts.read_hash(line)
    assert verdicts.read_hash("passed, diff:xyz") is None and verdicts.read_hash("") is None
    assert verdicts.describe(result(outcome="unsure", reason="r")).startswith("not settled: r")


def test_exit_codes_and_the_state_that_is_published():
    assert [(result(outcome=o).exit_code, result(outcome=o).state) for o in ("pass", "fail", "unsure")] == [
        (0, "success"), (1, "failure"), (1, "failure")]


def test_the_result_as_data_holds_rounds_findings_and_what_the_reviewer_was_given():
    data = result(rules={"files": [{"path": "AGENTS.md", "chars": 10}], "skipped": []},
                  lessons={"items": [], "down": ["corpus: not set up"], "left_out": 0}, threads=2).to_dict()
    json.dumps(data)
    assert (data["pr"], data["sha"], data["outcome"], data["score"], data["threshold"]) == (7, SHA, "fail", 0.41, 0.8)
    assert data["rounds"] == [{"number": 1, "score": 0.41, "reviews": [
        {"reviewer": "codex", "model": "gpt-5.5", "verdict": "approve", "summary": "Summary.", "seconds": 12.5,
         "score": 0.41, "piece": 0, "of": 0, "tried": [{"peer": "codex", "model": "gpt-5.5", "outcome": "answered",
                                                        "reason": "", "seconds": 12.5}]}]}]
    assert [(f["id"], f["severity"], f["flagged"]) for f in data["findings"]] == [(4, "blocking", False), (5, "minor", True)]
    assert data["lessons"]["down"] == ["corpus: not set up"] and data["threads"] == 2 and data["published"] is False


def test_the_comment_names_reviewers_models_rounds_score_findings_and_what_was_skipped():
    run = reviewing.Run()
    run.skip("devin", "usage limit reached")
    run.timed_out.append("cursor")
    run.notes.append("policy.rank failed")
    run.count_jev(0.0031)
    text = verdicts.markdown(result(
        rules={"files": [{"path": "AGENTS.md", "chars": 10}], "skipped": [{"path": "CLAUDE.md", "why": "does not fit"}]},
        lessons={"items": [{"id": "corpus:4", "source": "corpus", "text": "cap retries"}], "down": ["claude-mem: timed out"],
                 "left_out": 1}, threads=3), run)
    assert text.startswith("## cmem-push review: failed\n")
    assert "Head `aaaaaaaaaaaa` into `staging`. 1 blocking finding in round 1." in text
    assert "Merge score 0.41 (passes at 0.80), 1 round." in text
    assert "| 1 | codex | gpt-5.5 | jev | 0.41 | 1 | 1 | 12.5 |" in text
    assert "- [blocking] app.py:7 no tenant filter (codex, round 1, finding 4)" in text
    assert "- [minor, no label given] the loop never ends (codex, round 1, finding 5)" in text
    assert "Repo rules read from `staging`: AGENTS.md. Skipped: CLAUDE.md (does not fit)." in text
    assert "Past lessons given to the reviewer: corpus:4. Could not be asked: claude-mem: timed out. 1 left out" in text
    assert "3 review threads already on the PR were given to the reviewer." in text
    assert "Skipped this run: devin (usage limit reached)." in text and "Timed out: cursor." in text
    assert "policy.rank failed" in text and "JEV: 1 call, $0.0031." in text
    assert "diff:0123456789abcdef" in text


def test_a_passing_comment_is_short_and_says_when_nothing_was_found():
    rounds = [judging.Round(1, [judging.Part(review(), 0.93, [])])]
    text = verdicts.markdown(result(outcome="pass", reason="no blocking finding and a merge score of 0.93 in round 1",
                                    rounds=rounds), reviewing.Run())
    assert text.startswith("## cmem-push review: passed\n") and "No findings." in text
    assert "No repo rule files were found on `staging`." in text and "Skipped this run" not in text


def test_publish_sets_the_status_posts_one_comment_and_asks_for_the_hosted_review(fake_gh):
    fake_gh.rule(r"^api repos/acme/widget/statuses/a{40} --method POST", {})
    fake_gh.rule(r"^pr comment 7 ", "")
    done = result(outcome="pass", reason="ok")
    verdicts.publish("acme/widget", done, "the body", hosted=True)
    status = fake_gh.calls("statuses")[0]["argv"]
    assert "state=success" in status and "context=cmem-push/review" in status
    assert "description=passed: ok diff:0123456789abcdef" in status
    assert [call["stdin"] for call in fake_gh.calls("pr comment")] == ["the body", "/devin review"]
    assert done.published is True
    verdicts.publish("acme/widget", result(), "second", hosted=False)
    assert "state=failure" in fake_gh.calls("statuses")[1]["argv"] and len(fake_gh.calls("pr comment")) == 3


def test_the_comment_shows_each_proof_and_never_a_local_home_folder(sandbox):
    kept = sandbox / ".cmem-push" / "proofs" / "1" / "test_tenant.py"
    kept.parent.mkdir(parents=True)
    kept.write_text("def test_tenant():\n    assert False\n")
    items = [judging.Item("blocking", "a", reviewer="codex", round=1, id=1, state="confirmed", test=str(kept),
                          why="a test written by opus fails on this head: AssertionError"),
             judging.Item("blocking", "b", reviewer="codex", round=1, id=2, state="unproven",
                          why=f"the model router was not found: {sandbox}/bin/route-model"),
             judging.Item("blocking", "c", reviewer="codex", round=1, id=3, state="disputed", why="the test passes")]
    text = verdicts.markdown(result(rounds=[judging.Round(1, [judging.Part(review(), 0.4, items)])]), reviewing.Run())
    assert "(codex, round 1, finding 1). Confirmed: a test written by opus fails on this head: AssertionError." in text
    assert "<details><summary>Failing test for finding 1 (1/test_tenant.py)</summary>" in text
    assert "def test_tenant():\n    assert False\n```" in text
    assert "(codex, round 1, finding 2). No proof was made: the model router was not found: ~/bin/route-model." in text
    assert "(codex, round 1, finding 3). Disputed, so it does not block: the test passes." in text
    assert str(sandbox) not in text
