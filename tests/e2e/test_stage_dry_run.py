"""stage --dry-run through the real CLI: what would land, why the rest would not, and nothing changed."""
import json

from cmem_push import ledger

A, B, C, D = ("a" * 40, "b" * 40, "c" * 40, "d" * 40)
WRITES = r"pr merge|pr edit|pr comment|--method"


def pr(number, sha, **over):
    return {"number": number, "title": f"Change {number}", "url": "", "isDraft": False, "author": {"login": "octo"},
            "baseRefName": "staging", "headRefName": f"feat/{number}", "headRefOid": sha, "mergeable": "MERGEABLE",
            "labels": [], "isCrossRepository": False, **over}


def on(fake_gh, sha, conclusion="success", review=("success", "boss")):
    fake_gh.rule(rf"commits/{sha}/check-runs", {"total_count": 1, "check_runs": [
        {"name": "tests", "status": "completed", "conclusion": conclusion}]})
    fake_gh.rule(rf"commits/{sha}/statuses", [] if review is None else [
        {"context": "cmem-push/review", "state": review[0], "description": "", "creator": {"login": review[1]}}])


def github(fake_gh, prs):
    fake_gh.rule(r"^pr list --repo acme/widget --state open --json", prs)
    fake_gh.rule(r"collaborators/boss/permission$", {"permission": "admin"})
    fake_gh.rule(r"collaborators/dev/permission$", {"permission": "write"})
    real = r"commits/(?!([0-9a-f])\1{39})[0-9a-f]{40}"  # the tip of staging: a real commit, with no checks
    fake_gh.rule(real + "/check-runs", {"total_count": 0, "check_runs": []})
    fake_gh.rule(real + "/statuses", [])


def test_dry_run_says_what_would_land_and_why_each_other_one_would_not(run_cli, fake_gh, git_repo):
    github(fake_gh, [pr(4, D, isDraft=True), pr(3, C, labels=[{"name": "hold"}]), pr(2, B), pr(1, A)])
    on(fake_gh, A)
    on(fake_gh, B, conclusion="failure", review=("success", "dev"))
    on(fake_gh, C, review=None)
    code, out, err = run_cli("stage", "--dry-run", "--repo", git_repo.path, "--json")
    found = json.loads(out)
    assert code == 0, err
    assert found["dry_run"] is True and found["base"] == "staging" and found["open"] == 4
    assert [entry["number"] for entry in found["ready"]] == [1]
    skipped = {entry["number"]: entry["reasons"] for entry in found["skipped"]}
    assert skipped[2] == ["checks failing: tests",
                          "the cmem-push/review status is from dev, who is neither an admin nor a trusted reviewer"]
    assert skipped[3] == ["has the hold label", "no cmem-push/review status on cccccccc"]
    assert skipped[4] == ["is a draft"]
    assert found["needs_review"] == [2, 3], "a draft is not waiting for a review; an untrusted status is no review"
    assert "would land  #1 Change 1 (octo, aaaaaaaa)" in err and "skipped     #4 Change 4: is a draft" in err
    assert "waiting for a review (stage reviews nothing itself): #2, #3" in err
    assert fake_gh.calls(WRITES) == [], "a dry run changes nothing on GitHub"


def test_a_listed_reviewer_is_trusted_and_check_runs_waiting_for_approval_are_listed(run_cli, fake_gh, git_repo):
    (git_repo.path / ".cmem-push.json").write_text(json.dumps({"review": {"trusted_reviewers": ["dev"]}}))
    github(fake_gh, [pr(2, B, isCrossRepository=True)])
    fake_gh.rule(rf"commits/{B}/check-runs", {"total_count": 1, "check_runs": [
        {"name": "ci", "status": "completed", "conclusion": "action_required"}]})
    fake_gh.rule(rf"commits/{B}/statuses", [
        {"context": "cmem-push/review", "state": "success", "description": "", "creator": {"login": "dev"}}])
    code, out, err = run_cli("stage", "--dry-run", "--repo", git_repo.path, "--json")
    found = json.loads(out)
    assert code == 0, err
    assert found["skipped"][0]["reasons"] == ["checks waiting for a maintainer's approval: ci"]
    assert found["waiting_approval"] == [{"number": 2, "checks": ["ci"]}] and found["needs_review"] == []
    assert "#2 has check runs a maintainer must approve on GitHub: ci" in err
    assert fake_gh.calls(r"collaborators") == [], "a listed reviewer needs no permission lookup"


def test_the_run_is_recorded_with_what_it_found(run_cli, fake_gh, git_repo):
    github(fake_gh, [pr(1, A)])
    on(fake_gh, A)
    code, out, _ = run_cli("stage", "--dry-run", "--repo", git_repo.path)
    assert code == 0 and "would land  #1" in out
    last = ledger.last("stage")
    assert last["outcome"] == "ok" and last["detail"]["ready"] == [1] and last["detail"]["skipped"] == []
    assert last["detail"]["steps"][0]["name"] == "read" and last["detail"]["steps"][0]["outcome"] == "ok"


def test_a_github_that_does_not_answer_is_blocked_not_an_empty_queue(run_cli, fake_gh, git_repo):
    fake_gh.rule(r".", stderr="gh: connection reset", code=1)
    code, out, err = run_cli("stage", "--dry-run", "--repo", git_repo.path, "--json")
    assert code == 3 and json.loads(out)["ok"] is False and "connection reset" in err
    assert ledger.last("stage")["outcome"] == "blocked"


def test_a_repo_with_no_github_origin_is_a_usage_error(run_cli, git_repo):
    git_repo.git("remote", "set-url", "origin", str(git_repo.origin))
    code, _, err = run_cli("stage", "--dry-run", "--repo", git_repo.path)
    assert code == 2 and "origin is on GitHub" in err


def test_a_stack_lands_bottom_up_and_a_held_part_holds_up_only_what_is_stacked_on_it(run_cli, fake_gh, git_repo):
    """#1 <- #2 <- #3 is one stack and is ready. #4 is parked with #5 on top of it. #6 stands alone."""
    from cmem_push import records
    github(fake_gh, [pr(6, "6" * 40), pr(5, "5" * 40, baseRefName="feat/4"),
                     pr(4, "4" * 40, labels=[{"name": "parked"}]), pr(3, C, baseRefName="feat/2"),
                     pr(2, B, baseRefName="feat/1"), pr(1, A)])
    for sha in (A, B, C, "5" * 40, "6" * 40):
        on(fake_gh, sha)
    on(fake_gh, "4" * 40, review=("failure", "boss"))
    records.add_pr_action("acme/widget", 4, "4" * 40, "blocked", note="out of tries: 2 confirmed findings open")
    code, out, err = run_cli("stage", "--dry-run", "--repo", git_repo.path, "--json")
    found = json.loads(out)
    assert code == 0, err
    assert [(entry["number"], entry.get("after")) for entry in found["ready"]] == [(1, None), (2, 1), (3, 2), (6, None)]
    skipped = {entry["number"]: entry["reasons"] for entry in found["skipped"]}
    assert skipped[4] == ["is parked: out of tries: 2 confirmed findings open", "cmem-push/review is failure on 44444444"]
    assert skipped[5] == ["is stacked on #4, which would not land (is parked: out of tries: 2 confirmed findings open)"]
    assert "would land  #2 Change 2 (octo, bbbbbbbb) after #1, once it is retargeted to staging" in err
    assert found["needs_review"] == [], "a parked pull request is not in the review queue"


def test_a_part_with_its_own_problem_names_it_and_a_stray_base_is_not_a_stack(run_cli, fake_gh, git_repo):
    github(fake_gh, [pr(3, C, baseRefName="release"), pr(2, B, baseRefName="feat/1", mergeable="CONFLICTING"),
                     pr(1, A, isDraft=True)])
    on(fake_gh, B)
    on(fake_gh, C)
    code, out, _ = run_cli("stage", "--dry-run", "--repo", git_repo.path, "--json")
    skipped = {entry["number"]: entry["reasons"] for entry in json.loads(out)["skipped"]}
    assert code == 0 and json.loads(out)["ready"] == []
    assert skipped[2] == ["conflicts with feat/1: left for resolve",
                          "is stacked on #1, which would not land (is a draft)"]
    assert skipped[3] == ["targets release, not staging"]


def test_pull_requests_stacked_in_a_loop_are_reported_and_never_land(run_cli, fake_gh, git_repo):
    github(fake_gh, [pr(2, B, baseRefName="feat/1"), pr(1, A, baseRefName="feat/2")])
    on(fake_gh, A)
    on(fake_gh, B)
    code, out, _ = run_cli("stage", "--dry-run", "--repo", git_repo.path, "--json")
    found = json.loads(out)
    assert code == 0 and found["ready"] == []
    assert [entry["reasons"] for entry in found["skipped"]] == [
        ["is stacked in a loop with #2, so it can never reach staging"],
        ["is stacked in a loop with #1, so it can never reach staging"]]
