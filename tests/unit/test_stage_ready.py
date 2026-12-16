"""Which open pull requests may land: what stage reads about one, and the reasons it gives."""
import pytest

from cmem_push import decision, gh, staging

SLUG = "acme/widget"
SHA = "a" * 40
PERMISSION = r"^api repos/acme/widget/collaborators/{}/permission$"


def pr(number=7, **over):
    return {"number": number, "title": f"Change {number}", "url": f"https://example.invalid/pull/{number}",
            "isDraft": False, "author": {"login": "octo"}, "baseRefName": "staging", "headRefName": f"feat/{number}",
            "headRefOid": SHA, "mergeable": "MERGEABLE", "labels": [], "isCrossRepository": False, **over}


def run(name="tests", status="completed", conclusion="success"):
    return {"name": name, "status": status, "conclusion": conclusion}


def status(context=staging.REVIEW, state="success", creator="boss", description=""):
    return {"context": context, "state": state, "creator": creator, "description": description, "created_at": ""}


def TRUST(login, context=None):  # boss is an admin, dev is not, and GitHub will not say what who is
    return {"boss": True, "dev": False, "who": None}[login]


def facts(**over):
    found = {"number": 7, "title": "Change 7", "author": "octo", "draft": False, "labels": [], "base": "staging",
             "head": "feat/7", "sha": SHA, "fork": False, "mergeable": "MERGEABLE", "ours": False,
             "runs": [run()], "statuses": [status()]}
    found = {**found, **over}
    if found["statuses"] is not None:
        found["statuses"] = decision.settled(found["statuses"], TRUST, staging.REVIEW, staging.PREFLIGHT)
    return found


def why_not(found, onto="staging"):
    """Every reason this pull request may not land on that branch."""
    return staging.judge([(found, onto)])[0]


def sorted_checks(runs, statuses):
    return decision.ask([decision.about_checks(SHA, runs, statuses)])[0]


def answers(fake_gh, runs, statuses, sha=SHA):
    fake_gh.rule(rf"commits/{sha}/check-runs", {"total_count": len(runs), "check_runs": runs})
    fake_gh.rule(rf"commits/{sha}/statuses", [{"context": s["context"], "state": s["state"],
                                              "description": s["description"], "creator": {"login": s["creator"]}}
                                             for s in statuses])


RED = run("e2e", conclusion="failure")


def test_check_runs_and_commit_statuses_are_sorted_into_green_failing_running_and_waiting():
    runs = [run("unit"), run("docs", conclusion="skipped"), run("lint", conclusion="neutral"),
            run("e2e", conclusion="failure"), run("slow", conclusion="timed_out"), run("stopped", conclusion="cancelled"),
            run("build", status="in_progress", conclusion=None), run("queued", status="queued", conclusion=None),
            run("fork", conclusion="action_required"), run("deploy", status="waiting", conclusion=None)]
    assert sorted_checks(runs, []) == {"failing": ["e2e", "slow", "stopped"], "waiting": ["fork", "deploy"], "reasons": [
        "checks failing: e2e, slow, stopped", "checks still running: build, queued",
        "checks waiting for a maintainer's approval: fork, deploy"]}
    assert sorted_checks(runs[:3], [])["reasons"] == [], "skipped and neutral are green"


def test_a_conclusion_github_adds_later_is_never_green():
    assert sorted_checks([run(), run("new", conclusion="brand_new")], [])["reasons"] == ["checks failing: new"]
    assert sorted_checks([run("odd", conclusion=None)], [])["reasons"] == ["checks failing: odd"]


def test_a_commit_status_counts_as_a_check_but_this_tools_own_statuses_do_not():
    statuses = [status("ci/crow/pr", "failure"), status("ci/crow/pr", "success"), status("ci/other", "pending"),
                status("ci/third", "error"), status("ci/ok", "success"), status(staging.REVIEW), status(staging.STAGING)]
    assert sorted_checks([], statuses)["reasons"] == ["checks failing: ci/crow/pr, ci/third", "checks still running: ci/other"], \
        "the newest status of a context is the one that counts"
    assert sorted_checks([], statuses[-2:])["reasons"] == ["has no checks on aaaaaaaa"]


def test_trust_is_an_admin_or_a_listed_reviewer_and_each_account_is_asked_once(fake_gh):
    fake_gh.rule(PERMISSION.format("boss"), {"permission": "admin"})
    fake_gh.rule(PERMISSION.format("dev"), {"permission": "write"})
    trust = staging.Trust(SLUG, ["Review-Bot"])
    assert trust("boss") is True and trust("boss") is True and trust("dev") is False
    assert trust("review-bot") is True and trust("") is False and trust(None) is False
    assert len(fake_gh.calls()) == 2, "a listed reviewer is never asked about, and nobody is asked twice"


def test_an_account_github_does_not_know_is_not_trusted_and_one_it_refuses_to_answer_about_is_unknown(fake_gh):
    fake_gh.rule(PERMISSION.format("ghost"), stderr="gh: Not Found (HTTP 404)", code=1)
    fake_gh.rule(PERMISSION.format("boss"), stderr="gh: Must have push access (HTTP 403)", code=1)
    fake_gh.rule(PERMISSION.format("flaky"), stderr="gh: connection reset", code=1)
    trust = staging.Trust(SLUG)
    assert trust("ghost") is False
    assert trust("boss") is None, "a contributor cannot read permissions: that is not a no"
    with pytest.raises(gh.GhError):
        trust("flaky")


def test_the_newest_status_from_a_trusted_account_decides():
    statuses = [status(creator="dev"), status(creator="who"), status(state="failure", description="score 0.41"),
                status(creator="nobody asks about this one"), status(staging.STAGING)]
    found, other = decision.ask([decision.about_status(SHA, listed, staging.REVIEW, TRUST)
                                 for listed in (statuses, [status(staging.STAGING)])])
    assert found == {"state": "failure", "description": "score 0.41", "ignored": [],
                     "reasons": ["cmem-push/review is failure on aaaaaaaa (score 0.41)"]}
    assert other == {"state": None, "description": "", "ignored": [],
                     "reasons": ["no cmem-push/review status on aaaaaaaa"]}


def test_a_ready_pull_request_has_no_reasons():
    assert why_not(facts()) == []


@pytest.mark.parametrize("over, said", [
    ({"draft": True, "runs": None, "statuses": None}, "is a draft"),
    ({"labels": ["bug", "Hold"]}, "has the hold label"),
    ({"labels": ["parked"]}, "is parked"),
    ({"base": "main"}, "targets main, not staging"),
    ({"mergeable": "CONFLICTING"}, "conflicts with staging: left for resolve"),
    ({"mergeable": "UNKNOWN"}, "GitHub has not said whether it can be merged"),
    ({"mergeable": "A_NEW_WORD"}, "GitHub has not said whether it can be merged"),
    ({"runs": []}, "has no checks on aaaaaaaa"),
    ({"runs": [run(), RED, run("lint", conclusion="timed_out")]}, "checks failing: e2e, lint"),
    ({"runs": [run(), run("build", "queued", None)]}, "checks still running: build"),
    ({"runs": [run(), run("fork", "waiting", None)]},
     "checks waiting for a maintainer's approval: fork"),
    ({"statuses": []},
     "no cmem-push/review status on aaaaaaaa"),
    ({"statuses": [status(state="failure", description="score 0.41")]},
     "cmem-push/review is failure on aaaaaaaa (score 0.41)"),
    ({"statuses": [status(state="pending")]},
     "cmem-push/review is pending on aaaaaaaa"),
    ({"statuses": [status(creator="dev"), status(creator="dev")]},
     "the cmem-push/review status is from dev, who is neither an admin nor a trusted reviewer"),
    ({"statuses": [status(creator="who")]},
     "cannot tell whether who may set cmem-push/review: GitHub refused the permission question"),
])
def test_each_thing_that_keeps_a_pull_request_back_is_named(over, said):
    reasons = why_not(facts(**over))
    assert len(reasons) == 1 and reasons[0].startswith(said), reasons


def test_every_reason_is_listed_not_only_the_first():
    reasons = why_not(facts(labels=["hold"], mergeable="CONFLICTING", runs=[RED, run("b", "queued", None)]))
    assert [reason.split(":")[0] for reason in reasons] == ["has the hold label", "conflicts with staging",
                                                            "checks failing", "checks still running"]


def test_look_reads_checks_and_the_review_status_on_the_head(fake_gh):
    answers(fake_gh, [run("unit")], [status(creator="boss"), status("ci/x", "success")])
    fake_gh.rule(PERMISSION.format("boss"), {"permission": "admin"})
    found = staging.look(SLUG, pr(labels=[{"name": "bug"}]), staging.Trust(SLUG))
    assert found == facts(labels=["bug"], url="https://example.invalid/pull/7", runs=[run("unit")],
                          statuses=[status(), status("ci/x")])
    assert why_not(found) == [] and found["review"]["state"] == "success" and found["preflight"]["state"] is None


def test_look_asks_nothing_more_about_a_draft(fake_gh):
    found = staging.look(SLUG, pr(isDraft=True), staging.Trust(SLUG))
    assert found["draft"] and found["runs"] is None and found["statuses"] is None and fake_gh.calls() == []


def test_an_unknown_mergeable_is_asked_again_before_it_is_reported(fake_gh):
    answers(fake_gh, [run()], [])
    fake_gh.rule(r"^pr view 7 .*--json mergeable$", {"mergeable": "UNKNOWN"}, times=1)
    fake_gh.rule(r"^pr view 7 .*--json mergeable$", {"mergeable": "CONFLICTING"})
    waits = []
    found = staging.look(SLUG, pr(mergeable="UNKNOWN"), staging.Trust(SLUG), sleep=waits.append)
    assert found["mergeable"] == "CONFLICTING" and waits == [staging.WAIT, staging.WAIT]


def test_a_mergeable_that_stays_unknown_is_reported_as_unknown(fake_gh):
    answers(fake_gh, [run()], [])
    fake_gh.rule(r"^pr view 7 .*--json mergeable$", {"mergeable": "UNKNOWN"})
    waits = []
    found = staging.look(SLUG, pr(mergeable="UNKNOWN"), staging.Trust(SLUG), sleep=waits.append)
    assert found["mergeable"] == "UNKNOWN" and len(waits) == staging.ASKS


def test_a_pull_request_gh_describes_badly_is_a_failed_call_not_a_crash(fake_gh):
    broken = pr()
    del broken["headRefOid"]
    with pytest.raises(gh.GhError):
        staging.look(SLUG, broken, staging.Trust(SLUG))
