"""End to end: a verdict this machine already reached on a head is told again, never asked for again."""
import json

from cmem_push import ledger, records, remembered
from fakes.model_fakes import APPROVE, CHANGES, fake_jev, fake_jury  # noqa: F401
from fakes.review_fakes import scene  # noqa: F401


def review(run_cli, scene, *more, pr=("7",)):
    code, out, err = run_cli("review", *pr, "--repo", scene.repo.path, "--json", *more)
    return code, json.loads(out), err


def models(fake_jury, fake_jev, answer, score):
    fake_jury.set(chain=["codex"], peers={"codex": answer})
    fake_jev.set(answers={"safe_to_merge": {"noul": score}})


def test_an_hourly_run_that_posts_nothing_asks_about_a_head_once(run_cli, scene, fake_jury, fake_jev):
    sha = scene.head()
    scene.gh.rule(r"^api repos/acme/widget/collaborators/octo/permission", {"permission": "read"}, first=True)
    scene.gh.rule(r"^pr list ", [{"number": 7, "isDraft": False, "title": "Fix retries"}])
    models(fake_jury, fake_jev, CHANGES, 0.3)
    code, data, err = review(run_cli, scene, "--comment", pr=("--all",))
    assert (code, len(fake_jury.calls("ask_peer")), len(scene.comments())) == (1, 1, 1), err
    for _ in range(2):
        code, data, err = review(run_cli, scene, "--comment", pr=("--all",))
        one, = data["pulls"]
        assert (code, one["outcome"], one["repeat_of"], one["score"]) == (0, "fail", sha, 0.3), err
        assert one["reason"] == "1 blocking finding in round 1" and one["rounds"] == []
        assert any("so nobody was asked again" in note for note in one["notes"])
        assert "[blocking] app.py:7 the delete has no tenant filter (open: unproven: " in one["earlier"][0]
    assert (len(fake_jury.calls("ask_peer")), len(fake_jev.calls()), len(scene.comments())) == (1, 1, 1)
    assert "0 reviewed, 0 already had a status, 1 not asked about again" in err
    assert len(records.reviews("acme/widget", 7)) == 1


def test_a_verdict_that_could_not_be_posted_is_posted_by_the_next_run(run_cli, scene, fake_jury, fake_jev):
    sha = scene.head()
    scene.gh.rule(r"^api repos/acme/widget/statuses/[0-9a-f]{40} --method POST", stderr="HTTP 502", code=1, first=True)
    models(fake_jury, fake_jev, APPROVE, 0.93)
    code, data, err = review(run_cli, scene)
    assert code == 3 and "HTTP 502" in data["error"] and scene.comments() == [], err
    kept, = ledger.recent_runs(1, command="review")[0]["detail"]["pulls"]
    assert (kept["sha"], kept["outcome"], kept["score"], kept["posted"]) == (sha, "pass", 0.93, False)
    scene.gh.rule(r"^api repos/acme/widget/statuses/[0-9a-f]{40} --method POST", {}, first=True)
    code, data, err = review(run_cli, scene)
    assert (code, data["outcome"], data["published"], data["repeat_of"]) == (0, "pass", True, sha), err
    assert len(fake_jury.calls("ask_peer")) == 1 and scene.statuses()[-1]["state"] == "success"
    assert scene.statuses()[-1]["description"].startswith("passed: no blocking finding and a merge score of 0.93")
    assert "so nobody was asked again" in scene.comments()[0] and "### What the review used" not in scene.comments()[0]


def test_force_a_new_diff_and_a_higher_threshold_ask_again(run_cli, scene, fake_jury, fake_jev):
    scene.head()
    models(fake_jury, fake_jev, APPROVE, 0.85)
    review(run_cli, scene, "--no-publish")
    assert review(run_cli, scene, "--no-publish")[1]["repeat_of"] == scene.sha
    assert review(run_cli, scene, "--no-publish", "--force")[1]["repeat_of"] == ""
    assert len(fake_jury.calls("ask_peer")) == 2
    (scene.repo.path / ".cmem-push.json").write_text(json.dumps({"review": {"threshold": 0.9}}))
    code, data, err = review(run_cli, scene, "--no-publish")
    assert (code, data["repeat_of"], len(fake_jury.calls("ask_peer"))) == (1, "", 3), err
    scene.head("app.py", "print('b')\n")
    assert review(run_cli, scene, "--no-publish")[1]["repeat_of"] == "" and len(fake_jury.calls("ask_peer")) == 4


def test_only_a_review_of_this_same_change_is_remembered(sandbox):
    def ran(**more):
        pull = {"repo": "acme/widget", "pr": 7, "sha": "a" * 40, "outcome": "fail", "diff_hash": "1" * 16, "blocking": True,
                "reviewed": True, **more}
        ledger.record_run("review", "acme/widget", "b", "a" * 40, "2026-01-01T00:00:00+00:00", 1, "failed", {"pulls": [pull]})
    ran(outcome="pass", blocking=False)
    for more in ({"reviewed": False}, {"pr": 8}, {"repo": "acme/other"}, {"diff_hash": "2" * 16}):
        ran(**more)
    ledger.record_run("review", "acme/widget", "b", "a" * 40, "2026-01-01T00:00:00+00:00", 1, "ok",
                      {"pulls": [{"repo": "acme/widget", "pr": 7, "sha": "a" * 40, "outcome": "fail"}]})  # an older version
    assert remembered.last("acme/widget", 7, "1" * 16)["outcome"] == "pass"
    assert remembered.last("acme/widget", 7, "3" * 16) is None


def rebased(scene, posted=()):
    """The same change on a new head, with the statuses the command has set where GitHub has them."""
    old = scene.sha
    scene.repo.git("commit", "-q", "--amend", "-m", f"reworded after {old}")
    scene.repo.git("push", "-q", "--force", "origin", f"HEAD:refs/heads/{scene.branch}")  # the throwaway origin
    scene.gh.rule(rf"^api repos/acme/widget/commits/{old}/statuses", [
        {"context": "cmem-push/review", "state": s["state"], "description": s["description"], "creator": {"login": "octo"}}
        for s in reversed(posted) if s["sha"] == old], first=True)
    pushed = getattr(scene, "pushed", []) + [{"beforeCommit": {"oid": old}}]
    scene.pushed = pushed
    scene.gh.rule(r"(?s)^api graphql .*timelineItems", {"data": {"repository": {"pullRequest": {"timelineItems": {
        "nodes": pushed}}}}}, first=True)
    return old


def queue(scene):
    scene.gh.rule(r"^pr list ", [{"number": 7, "isDraft": False, "title": "Fix retries"}])
    return ("--all",)


def test_a_blocking_finding_on_an_unchanged_change_fails_the_new_head_without_a_reviewer(run_cli, scene, fake_jury,
                                                                                       fake_jev, monkeypatch, sandbox):
    first, every = scene.head(), queue(scene)
    models(fake_jury, fake_jev, CHANGES, 0.3)
    code, data, err = review(run_cli, scene, pr=every)
    assert code == 1, err
    for turn in range(2):  # the second time from a machine whose ledger is empty, with only GitHub to go by
        if turn:
            monkeypatch.setenv("CMEM_PUSH_HOME", str(sandbox / "fresh"))
        old = rebased(scene, scene.statuses())
        new = scene.at(push=False)
        code, data, err = review(run_cli, scene, pr=every)
        one, = data["pulls"]
        assert (code, one["outcome"], one["sha"], one["published"]) == (0, "fail", new, True), err
        assert one["reason"] == f"a blocking finding is open on this same change, reviewed on {(first, old)[turn][:12]}"
        assert scene.statuses()[-1]["sha"] == new and scene.statuses()[-1]["state"] == "failure"
        assert "so nobody was asked again" in scene.comments()[-1] and "/devin" not in scene.comments()[-1]
    assert (len(fake_jury.calls("ask_peer")), len(fake_jev.calls())) == (1, 1)
    code, data, err = review(run_cli, scene, "--force", pr=every)
    assert len(fake_jury.calls("ask_peer")) == 1, "--all --force does not ask about a blocked change either"
    models(fake_jury, fake_jev, APPROVE, 0.9)
    code, data, err = review(run_cli, scene, "--force")
    assert (code, data["outcome"], len(fake_jury.calls("ask_peer"))) == (0, "pass", 2), err


def test_an_ordinary_push_that_changes_nothing_is_not_asked_about_again(run_cli, scene, fake_jury, fake_jev, monkeypatch,
                                                                      sandbox):
    old, every = scene.head(), queue(scene)
    models(fake_jury, fake_jev, CHANGES, 0.3)
    review(run_cli, scene, pr=every)
    monkeypatch.setenv("CMEM_PUSH_HOME", str(sandbox / "fresh"))
    scene.repo.git("commit", "-q", "--allow-empty", "-m", "again")
    status = scene.statuses()[-1]
    scene.gh.rule(rf"^api repos/acme/widget/commits/{old}/statuses", [
        {"context": "cmem-push/review", "state": "failure", "description": status["description"],
         "creator": {"login": "octo"}}], first=True)
    scene.at()
    code, data, err = review(run_cli, scene, pr=every)
    assert (data["pulls"][0]["repeat_of"], len(fake_jury.calls("ask_peer"))) == (old, 1), err


def test_a_dismissed_finding_a_changed_line_and_a_label_taken_off_each_bring_the_reviewer_back(run_cli, scene, fake_jury,
                                                                                            fake_jev):
    scene.head()
    models(fake_jury, fake_jev, CHANGES, 0.3)
    code, data, err = review(run_cli, scene)
    fake_jev.set(answers={"safe_to_merge": {"noul": 0.3}, **{f"f{n}": {"noul": 0.1} for n in range(1, 20)}})
    review(run_cli, scene, "--dismiss", str(data["findings"][0]["id"]), "the caller filters", pr=())
    rebased(scene, scene.statuses())
    scene.at(push=False)
    code, data, err = review(run_cli, scene)
    assert (data["repeat_of"], len(fake_jury.calls("ask_peer"))) == ("", 2), err
    scene.head("app.py", "print('b')\n")
    code, data, err = review(run_cli, scene)
    assert (data["repeat_of"], len(fake_jury.calls("ask_peer"))) == ("", 3), err
    scene.gh.rule(r"^label create |^pr edit ", "")
    (scene.repo.path / ".cmem-push.json").write_text(json.dumps({"review": {"max_heads": 1}}))
    code, data, err = review(run_cli, scene, "--force")
    assert data["parked"] and len(fake_jury.calls("ask_peer")) == 4, err
    old = rebased(scene, scene.statuses())
    scene.at(push=False, labels=[{"name": "parked"}])
    code, data, err = review(run_cli, scene)
    assert (data["repeat_of"], data["parked"]) == (old, data["reason"]) and len(fake_jury.calls("ask_peer")) == 4, err
    assert f"this same change was reviewed on head {old[:7]}" in scene.comments()[-1]
    assert "--remove-label" not in str(scene.gh.calls(r"^pr edit ")), "the label stays: the change is the same"
    rebased(scene, scene.statuses())
    scene.at(push=False)
    code, data, err = review(run_cli, scene)
    assert (data["repeat_of"], len(fake_jury.calls("ask_peer"))) == ("", 5), err


def test_a_verdict_no_model_gave_is_worked_out_again_and_its_report_is_posted_once(run_cli, scene, fake_jury, fake_jev):
    rules = scene.repo.path / ".cmem-push.json"
    scene.head()
    scene.gh.rule(r"^api repos/acme/widget/collaborators/octo/permission", {"permission": "read"}, first=True)
    rules.write_text(json.dumps({"paths": {"forbidden": [{"glob": "app.py", "why": "built by the release"}]}}))
    models(fake_jury, fake_jev, APPROVE, 0.93)
    for turn in range(2):
        code, data, err = review(run_cli, scene, "--comment")
        assert (code, data["outcome"], data["repeat_of"], len(scene.comments())) == (1, "fail", "", 1), err
        assert ledger.recent_runs(1, command="review")[0]["detail"]["nothing_to_do"] is bool(turn)
    assert fake_jury.calls() == []
    rules.unlink()
    code, data, err = review(run_cli, scene, "--comment")
    assert (code, data["outcome"], len(fake_jury.calls("ask_peer"))) == (0, "pass", 1), "the rule is gone, so it is reviewed"
    assert len(scene.comments()) == 2, err
