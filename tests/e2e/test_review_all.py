"""End to end: `cmem-push review --all` reviews every open pull request into the base branch."""
import json

from cmem_push import ledger, opening
from fakes.model_fakes import APPROVE, fake_jev, fake_jury  # noqa: F401
from fakes.review_fakes import CHECKS, scene  # noqa: F401


def another(scene, number, name="other.py", content="print('b')\n", statuses=(), push=True, **pr):
    """One more open pull request: its own branch off staging, and the fake gh's answers about it."""
    repo, branch = scene.repo, f"feat/pr-{number}"
    repo.git("checkout", "-q", "-b", branch, "origin/staging")
    sha = repo.commit(name, content)
    if push:
        repo.git("push", "-q", "origin", f"HEAD:refs/heads/{branch}")
    view = {"number": number, "title": f"Change {name}", "body": "", "state": "OPEN", "url": "", "isDraft": False,
            "author": {"login": "octo"}, "baseRefName": "staging", "headRefName": branch, "headRefOid": sha,
            "labels": [], "isCrossRepository": False, **pr}
    scene.gh.rule(rf"^pr view {number} ", view, first=True)
    scene.gh.rule(rf"^api repos/acme/widget/commits/{sha}/statuses", list(statuses), first=True)
    scene.gh.rule(rf"^api repos/acme/widget/commits/{sha}/check-runs", CHECKS, first=True)
    return {"number": number, "isDraft": view["isDraft"], "title": view["title"]}, sha


def review_all(run_cli, scene, *more):
    code, out, err = run_cli("review", "--all", "--repo", scene.repo.path, "--json", *more)
    return code, json.loads(out), err


def test_all_reviews_each_open_pr_on_its_own_and_one_that_cannot_be_reviewed_stops_no_other(run_cli, scene, fake_jury,
                                                                                         fake_jev):
    seven = scene.head()
    eight, sha8 = another(scene, 8)
    draft, _ = another(scene, 9, "draft.py", isDraft=True)
    done, sha10 = another(scene, 10, "done.py", statuses=[{"context": "cmem-push/review", "state": "failure",
                                                           "description": "failed: 1 blocking finding in round 1",
                                                           "creator": {"login": "octo"}}])
    sha11 = "f" * 40  # a head that origin does not have
    gone, _ = another(scene, 11, "gone.py", push=False, headRefOid=sha11)
    scene.gh.rule(rf"^api repos/acme/widget/commits/{sha11}/statuses", [])
    scene.gh.rule(r"^pr list ", [gone, done, draft, eight, {"number": 7, "isDraft": False, "title": "Fix retries"}])
    fake_jury.set(chain=["codex"], peers={"codex": APPROVE})
    fake_jev.set(answers={"safe_to_merge": {"noul": 0.9}})
    code, data, err = review_all(run_cli, scene)
    assert code == 3, err
    assert [(pull["pr"], pull["outcome"], pull["already"]) for pull in data["pulls"]] == [
        (7, "pass", False), (8, "pass", False), (10, "fail", True)]
    assert data["skipped"] == [{"pr": 9, "why": "it is a draft"}]
    blocked, = data["blocked"]
    assert blocked["pr"] == 11 and f"cannot get the head of PR #11 ({sha11[:12]}) from origin" in blocked["error"]
    assert (data["base"], data["ok"], data["exit_code"]) == ("staging", False, 3)
    assert sorted(s["sha"] for s in scene.statuses()) == sorted([seven, sha8]), "a status for each one reviewed"
    assert "--base staging" in " ".join(scene.gh.calls(r"^pr list ")[0]["argv"])
    for line in ("PR #7 Fix retries", "PR #8 Change other.py", "PR #9: skipped (it is a draft)",
                 "PR #10 Change done.py", "PR #11: could not be reviewed", "2 reviewed, 1 already had a status, "
                 "1 skipped, 1 could not be reviewed"):
        assert line in err, line
    run = ledger.recent_runs(1, command="review")[0]
    assert run["outcome"] == "blocked" and [pull["pr"] for pull in run["detail"]["pulls"]] == [7, 8, 10]
    assert {step["name"] for step in run["detail"]["steps"]} >= {"#7 review", "#8 review", "#11 diff"}
    assert run["detail"]["jev_calls"] == 2, "one Run object for the whole command"


def test_all_fails_when_a_pr_reviewed_in_this_run_did_not_pass_and_passes_when_there_is_nothing_to_do(run_cli, scene,
                                                                                                  fake_jury, fake_jev):
    scene.head()
    leak, _ = another(scene, 8, "settings.py", f"TOKEN = '{'AKIA' + 'ABCDEFGHIJKLMNOP'}'\n")
    scene.gh.rule(r"^pr list ", [{"number": 7, "isDraft": False, "title": "Fix retries"}, leak])
    fake_jury.set(chain=["codex"], peers={"codex": APPROVE})
    fake_jev.set(answers={"safe_to_merge": {"noul": 0.9}})
    code, data, err = review_all(run_cli, scene)
    assert (code, [(pull["pr"], pull["outcome"]) for pull in data["pulls"]], data["blocked"]) == (
        1, [(7, "pass"), (8, "fail")], []), err
    scene.gh.rule(r"^pr list ", [], first=True)
    code, data, err = review_all(run_cli, scene)
    assert (code, data["pulls"], data["ok"]) == (0, [], True) and "no open pull request into staging" in err


def test_all_takes_no_pr_and_no_dismiss(run_cli, scene):
    scene.head()
    for more in (("7",), ("--dismiss", "1", "why")):
        code, out, err = run_cli("review", "--all", *more, "--repo", scene.repo.path, "--json")
        assert code == 2 and "--all" in json.loads(out)["error"], err


def test_all_reviews_a_later_part_of_our_own_split_though_it_is_a_draft(run_cli, scene, fake_jury, fake_jev):
    seven = scene.head()
    body = f"{opening.START}\nPart 2 of 2\n{opening.END}\n"
    part, sha = another(scene, 8, isDraft=True, headRefName="feat/big-part-2", body=body)
    mine, _ = another(scene, 9, "mine.py", isDraft=True, headRefName="feat/mine", body=body)
    scene.gh.rule(r"^pr list ", [{"number": 7, "isDraft": False, "title": "Fix retries"}, part, mine])
    fake_jury.set(chain=["codex"], peers={"codex": APPROVE})
    fake_jev.set(answers={"safe_to_merge": {"noul": 0.9}})
    code, data, err = review_all(run_cli, scene)
    assert code == 0, err
    assert [(pull["pr"], pull["outcome"]) for pull in data["pulls"]] == [(7, "pass"), (8, "pass")]
    assert data["skipped"] == [{"pr": 9, "why": "it is a draft"}], "a draft a person opened waits for them"
    assert sorted(s["sha"] for s in scene.statuses()) == sorted([seven, sha])
