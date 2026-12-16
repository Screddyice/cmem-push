"""End to end: a pass moves to a new head only with the same change and a trusted status."""
import json

from cmem_push import carrying, cli, ledger, records
from fakes.model_fakes import APPROVE, fake_jev, fake_jury  # noqa: F401
from fakes.review_fakes import scene  # noqa: F401


def review(run_cli, scene, *more):
    code, out, err = run_cli("review", "7", "--repo", scene.repo.path, "--json", *more)
    return code, json.loads(out), err


def passed(run_cli, scene, fake_jury, fake_jev, content="print('a')\n"):
    """Review head one to a pass, and give the fake gh the status the command set on it."""
    old = scene.head("app.py", content)
    fake_jury.set(chain=["codex"], peers={"codex": APPROVE})
    fake_jev.set(answers={"safe_to_merge": {"noul": 0.93}})
    code, data, err = review(run_cli, scene)
    assert code == 0, err
    return old, scene.statuses()[-1], data["diff_hash"]


def had(scene, old, status, creator="octo"):
    """Give the fake gh the status the command set on an earlier head."""
    scene.gh.rule(rf"^api repos/acme/widget/commits/{old}/statuses", [
        {"context": "cmem-push/review", "state": status["state"], "description": status["description"],
         "creator": {"login": creator}}], first=True)


def reworded(scene, old, status, creator="octo", **more):
    """A new head with the same diff (the commit message changed), and the old head's status as GitHub has it."""
    scene.repo.git("commit", "-q", "--amend", "-m", "reworded")
    scene.repo.git("push", "-q", "--force", "origin", f"HEAD:refs/heads/{scene.branch}")  # the throwaway origin
    had(scene, old, status, creator)
    return scene.at(push=False, **more)


def test_a_rebase_with_the_same_diff_carries_the_pass_and_asks_no_reviewer(run_cli, scene, fake_jury, fake_jev):
    old, status, digest = passed(run_cli, scene, fake_jury, fake_jev)
    asked, scored = len(fake_jury.calls("ask_peer")), len(fake_jev.calls())
    new = reworded(scene, old, status)
    code, data, err = review(run_cli, scene)
    assert (code, data["outcome"], data["sha"], data["carried_from"], data["diff_hash"]) == (0, "pass", new, old, digest), err
    assert data["reason"] == (f"it adds and removes the same lines as {old[:12]}, which passed, so that pass was carried "
                              "to this head")
    assert (len(fake_jury.calls("ask_peer")), len(fake_jev.calls())) == (asked, scored), "no reviewer and no scorer"
    last = scene.statuses()[-1]
    assert (last["sha"], last["state"]) == (new, "success") and last["description"].endswith(f" diff:{digest}")
    body = scene.comments()[-1]
    assert f"Head `{new[:12]}` into `staging`. It adds and removes the same lines as {old[:12]}" in body
    assert "/devin review" not in body and "### What the review used" not in body
    assert [row["sha"] for row in records.reviews("acme/widget", 7)] == [old], "a carried pass is not a review"
    assert records.last_pr_action("acme/widget", 7) is None, "the last PR action decides triage; a carry is not one"
    pull, = ledger.recent_runs(1, command="review")[0]["detail"]["pulls"]
    assert (pull["sha"], pull["outcome"], pull["carried_from"]) == (new, "pass", old) and "\ncarry: " in err


def test_a_restack_over_a_changed_base_carries_the_pass_though_line_numbers_and_context_moved(run_cli, scene, fake_jury,
                                                                                              fake_jev):
    repo, lines = scene.repo, [f"line {n}\n" for n in range(30)]
    repo.git("checkout", "-q", "staging")
    repo.commit("app.py", "".join(lines))
    repo.git("push", "-q", "origin", "staging")
    repo.git("checkout", "-q", "-B", scene.branch, "staging")
    old, status, digest = passed(run_cli, scene, fake_jury, fake_jev, "".join([*lines[:20], "new\n", *lines[21:]]))
    below = ["top\n"] * 4 + [*lines[:18], "near\n", *lines[19:]]  # the part below grew, right up to this change
    repo.git("checkout", "-q", "staging")
    repo.commit("app.py", "".join(below))
    repo.git("push", "-q", "origin", "staging")
    repo.git("checkout", "-q", "-B", scene.branch, "staging")
    repo.commit("app.py", "".join(below).replace("line 20\n", "new\n"))
    repo.git("push", "-q", "--force", "origin", f"HEAD:refs/heads/{scene.branch}")  # the throwaway origin
    had(scene, old, status)
    new = scene.at(push=False)
    code, data, err = review(run_cli, scene)
    assert (code, data["sha"], data["carried_from"], data["diff_hash"]) == (0, new, old, digest), err
    assert len(fake_jury.calls("ask_peer")) == 1


def test_a_changed_diff_or_an_untrusted_status_is_reviewed_again(run_cli, scene, fake_jury, fake_jev):
    old, status, digest = passed(run_cli, scene, fake_jury, fake_jev)
    scene.gh.rule(r"^api repos/acme/widget/collaborators/mallory/permission", {"permission": "write"})
    reworded(scene, old, status, creator="mallory")
    code, data, err = review(run_cli, scene)
    assert (code, data["carried_from"], len(fake_jury.calls("ask_peer"))) == (0, "", 2), err
    assert any("set by mallory, who is neither an admin nor in review.trusted_reviewers" in note for note in data["run"]["notes"])
    changed = scene.head("app.py", "print('b')\n")
    code, data, err = review(run_cli, scene)
    assert (data["sha"], data["carried_from"], len(fake_jury.calls("ask_peer"))) == (changed, "", 3), err
    assert data["diff_hash"] != digest


def test_force_reviews_the_same_diff_again_and_no_publish_carries_without_posting(run_cli, scene, fake_jury, fake_jev):
    old, status, _ = passed(run_cli, scene, fake_jury, fake_jev)
    reworded(scene, old, status)
    posted = len(scene.statuses())
    code, data, err = review(run_cli, scene, "--no-publish")
    assert (code, data["carried_from"], data["published"], len(scene.statuses())) == (0, old, False, posted), err
    code, data, err = review(run_cli, scene, "--force")
    assert (code, data["carried_from"], len(fake_jury.calls("ask_peer"))) == (0, "", 2), err


def test_an_ordinary_push_that_leaves_the_change_as_it_was_carries_the_pass_on_a_machine_with_no_ledger(
        run_cli, scene, fake_jury, fake_jev, monkeypatch, sandbox):
    old, status, _ = passed(run_cli, scene, fake_jury, fake_jev)
    had(scene, old, status)
    monkeypatch.setenv("CMEM_PUSH_HOME", str(sandbox / "fresh"))
    scene.repo.git("commit", "-q", "--allow-empty", "-m", "run the checks again")
    new = scene.at()
    code, data, err = review(run_cli, scene)
    assert (code, data["sha"], data["carried_from"], len(fake_jury.calls("ask_peer"))) == (0, new, old, 1), err


def test_a_blocked_change_is_still_blocked_twelve_ordinary_pushes_later_on_a_machine_with_no_ledger(
        run_cli, scene, fake_jury, fake_jev, monkeypatch, sandbox):
    old, _, digest = passed(run_cli, scene, fake_jury, fake_jev)
    had(scene, old, {"state": "failure", "description": f"failed: 1 blocking finding in round 1 diff:{digest}"})
    monkeypatch.setenv("CMEM_PUSH_HOME", str(sandbox / "fresh"))
    for n in range(12):
        scene.repo.git("commit", "-q", "--allow-empty", "-m", f"run the checks again {n}")
        new = scene.at()
    code, data, err = review(run_cli, scene)
    assert (code, data["sha"], data["outcome"], data["repeat_of"]) == (1, new, "fail", old), err
    assert len(fake_jury.calls("ask_peer")) == 1, "the same change gets no fresh chance to pass"


def test_a_block_only_github_can_list_is_not_lost_when_the_list_cannot_be_read(run_cli, scene, fake_jury, fake_jev,
                                                                              monkeypatch, sandbox):
    """Another machine's block on a head a force push replaced: with the list unread, nothing else points at it."""
    old, _, digest = passed(run_cli, scene, fake_jury, fake_jev)
    blocked = {"state": "failure", "description": f"failed: 1 blocking finding in round 1 diff:{digest}"}
    new = reworded(scene, old, blocked)
    monkeypatch.setenv("CMEM_PUSH_HOME", str(sandbox / "fresh"))
    listed = r"(?s)^api graphql .*timelineItems"
    scene.gh.rule(listed, {"data": {"repository": {"pullRequest": {"timelineItems": {"nodes": [
        {"beforeCommit": {"oid": old}}]}}}}}, first=True)
    scene.gh.rule(listed, stderr="HTTP 502", code=1, times=1, first=True)
    posted = len(scene.statuses())
    code, data, err = review(run_cli, scene)
    assert code == 3 and "HTTP 502" in data["error"] and len(scene.statuses()) == posted, err
    code, data, err = review(run_cli, scene)
    assert (code, data["sha"], data["outcome"], data["repeat_of"]) == (1, new, "fail", old), err
    assert len(fake_jury.calls("ask_peer")) == 1


def test_no_more_commits_below_the_head_are_read_than_the_report_says(scene, fake_jury, fake_jev, monkeypatch, capsys):
    monkeypatch.setattr(carrying, "HEADS", 3)
    scene.head()
    for n in range(8):
        scene.repo.git("commit", "-q", "--allow-empty", "-m", f"again {n}")
    new = scene.at()
    fake_jury.set(chain=["codex"], peers={"codex": APPROVE})
    fake_jev.set(answers={"safe_to_merge": {"noul": 0.93}})
    cli.main(["review", "7", "--repo", str(scene.repo.path), "--json"])  # in this process, where HEADS is 3
    data = json.loads(capsys.readouterr().out)
    read = {call["argv"][1].split("/")[4] for call in scene.gh.calls(r"^api repos/acme/widget/commits/[0-9a-f]{40}/statuses")}
    assert read - {new} == set(scene.repo.git("rev-list", "--max-count=3", f"{new}~1").split())
    assert "only the 3 commits right below this head were checked for an earlier verdict, not any below those" in \
        data["run"]["notes"]
