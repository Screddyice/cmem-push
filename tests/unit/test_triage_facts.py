"""The facts triage gathers about an open PR without asking a model."""
import json

import pytest

from cmem_push import config, gh, jury, triage_facts as facts, triage_landed as landed, triage_verdict
from fakes.model_fakes import fake_jev, fake_jury  # noqa: F401
from fakes.pr_fakes import pr_world  # noqa: F401

LINES = "".join(f"line {n}\n" for n in range(1, 31))
SLUG = "acme/widget"


@pytest.fixture
def world(pr_world):
    pr_world.repo.commit("app.py", LINES, "add app")
    pr_world.repo.git("push", "-q", "origin", "main")
    pr_world.repo.git("fetch", "-q", "origin")
    return pr_world


def gather(world, number, approved=False, settings=None):
    repo = world.repo
    if settings:
        (repo.path / ".cmem-push.json").write_text(json.dumps(settings))
    cfg = config.load(repo.path)
    shapes = {}
    for pr in facts.open_prs(SLUG, ["main", "staging"]):
        ref = landed.fetch_head(repo.path, pr["number"], pr["headRefOid"])
        shapes[pr["number"]] = facts.shape(repo.path, pr, ref, "origin/main")
    pr = next(pr for pr in facts.open_prs(SLUG, ["main"]) if pr["number"] == number)
    return facts.gather(repo.path, SLUG, cfg, pr, shapes, "origin/main", facts.Checks(SLUG), approved)


def test_open_prs_into_either_branch_are_listed_once_in_number_order(world):
    world.pr(9, [("a.txt", "a\n")])
    world.pr(3, [("b.txt", "b\n")], base="staging")
    world.publish()
    found = facts.open_prs(SLUG, ["main", "staging", "main"])
    assert [pr["number"] for pr in found] == [3, 9]
    assert "maintainerCanModify" in world.gh.calls("pr list")[0]["joined"]


def test_the_plain_facts_come_from_github_and_git(world):
    world.pr(7, [("app.py", LINES.replace("line 1\n", "LINE ONE\n", 1)), ("bun.lock", "x" * 5000)], author="octo",
             isDraft=True, isCrossRepository=True, maintainerCanModify=False,
             closingIssuesReferences=[{"number": 41}, {"number": 42}], labels=[{"name": "hold"}])
    world.publish()
    found = gather(world, 7)
    assert (found["number"], found["author"], found["draft"], found["may_edit"]) == (7, "octo", True, False)
    assert found["issues"] == [41, 42] and found["hold_label"] is True and found["mergeable"] == "MERGEABLE"
    assert found["files"] == ["app.py", "bun.lock"]
    assert found["size"]["files"] == 1 and 0 < found["size"]["bytes"] < 1000, "the lockfile is left out of the size"
    assert found["pushed_at"].startswith("20")


def test_a_branch_in_this_repo_or_one_maintainers_may_edit_can_be_edited(world):
    world.pr(1, [("a.txt", "a\n")], isCrossRepository=False, maintainerCanModify=False)
    world.pr(2, [("b.txt", "b\n")], isCrossRepository=True, maintainerCanModify=True)
    world.publish()
    assert gather(world, 1)["may_edit"] and gather(world, 2)["may_edit"]


def test_an_unknown_mergeable_is_asked_again_before_it_is_reported(world, monkeypatch):
    monkeypatch.setattr(facts, "WAIT", 0)
    world.pr(7, [("a.txt", "a\n")], mergeable="UNKNOWN")
    world.publish()
    world.gh.rule(r"^pr view 7 --repo acme/widget --json mergeable$", {"mergeable": "CONFLICTING"}, first=True)
    world.gh.rule(r"^pr view 7 --repo acme/widget --json mergeable$", {"mergeable": "UNKNOWN"}, times=1, first=True)
    assert gather(world, 7)["mergeable"] == "CONFLICTING"
    assert len(world.gh.calls("--json mergeable$")) == 2
    world.gh.rule(r"^pr view 7 --repo acme/widget --json mergeable$", {"mergeable": "UNKNOWN"}, first=True)
    assert gather(world, 7)["mergeable"] == "UNKNOWN", "still unknown after the retries is reported as unknown"


def test_a_failing_check_that_also_fails_on_the_base_is_marked_as_not_the_prs(world):
    world.pr(7, [("a.txt", "a\n")])
    world.checks(7, [("lint", "success"), ("test", "failure"), ("e2e", "failure"), ("build", None)])
    world.checks(world.repo.git("rev-parse", "origin/main"), [("test", "success"), ("e2e", "failure")])
    world.publish()
    ci = gather(world, 7)["ci"]
    assert ci["state"] == "failing" and ci["failing"] == [{"name": "test", "on_base": False},
                                                         {"name": "e2e", "on_base": True}]
    assert ci["pending"] == ["build"]
    assert ci["summary"] == "failing: test, e2e (also fails on the base); pending: build"


@pytest.mark.parametrize("runs, state, summary", [
    ([], "none", "no checks"),
    ([("test", "success"), ("lint", "skipped")], "green", "green (2)"),
    ([("test", "success"), ("build", None)], "pending", "pending: build"),
    ([("e2e", "failure")], "base", "failing only where the base fails too: e2e"),
    ([("e2e", "failure"), ("build", None)], "pending", "failing only where the base fails too: e2e; pending: build"),
])
def test_ci_states(world, runs, state, summary):
    world.pr(7, [("a.txt", "a\n")])
    world.checks(7, runs)
    world.checks(world.repo.git("rev-parse", "origin/main"), [("e2e", "failure")])
    world.publish()
    ci = gather(world, 7)["ci"]
    assert (ci["state"], ci["summary"]) == (state, summary)


def test_base_checks_are_read_once_for_all_prs(world):
    world.pr(1, [("a.txt", "a\n")])
    world.pr(2, [("b.txt", "b\n")])
    for number in (1, 2):
        world.checks(number, [("test", "failure")])
    world.publish()
    checks = facts.Checks(SLUG)
    base = world.repo.git("rev-parse", "origin/main")
    for number in (1, 2):
        facts.ci(checks, world.prs[number]["headRefOid"], base)
    assert len(world.gh.calls(f"commits/{base}/check-runs")) == 1


def test_unresolved_threads_and_maintainer_comments_are_facts(world):
    world.pr(7, [("a.txt", "a\n")])
    world.threads(7, [{"author": "bugbot", "bot": True, "body": "P1: the token is logged", "path": "a.txt"},
                      {"author": "maint", "body": "please rename", "path": "a.txt"},
                      {"author": "bugbot", "bot": True, "body": "fixed already", "resolved": True}])
    world.comments(7, [{"author": "maint", "association": "OWNER", "body": "Hold this until the release.\n" + "x" * 900},
                       {"author": "drive-by", "association": "NONE", "body": "+1"},
                       {"author": "octo", "association": "CONTRIBUTOR", "body": "done", "at": "2026-12-12T00:00:00Z"}])
    world.publish()
    found = gather(world, 7)
    assert [(t["author"], t["bot"], t["path"]) for t in found["threads"]] == [("bugbot", True, "a.txt"),
                                                                             ("maint", False, "a.txt")]
    assert found["threads"][0]["body"] == "P1: the token is logged"
    said, = found["maintainer_comments"]
    assert said["author"] == "maint" and said["body"].startswith("Hold this")
    shown = triage_verdict.facts_text(found)
    assert "Hold this until the release. xxx" in shown and "[clipped to fit]" in shown and "x" * 400 not in shown
    assert [(c["author"], c["created_at"]) for c in found["comments"]][-1] == ("octo", "2026-12-12T00:00:00Z")


SECRET = "ghp_" + "a1B2" * 9


@pytest.mark.parametrize("before", ["x" * 900 + " ", "x" * 385 + " "], ids=["after-the-limit", "across-the-limit"])
@pytest.mark.parametrize("where", ["threads", "comments"])
def test_a_secret_past_what_is_shown_of_a_thread_or_comment_reaches_no_model(world, fake_jury, fake_jev, where, before):
    world.pr(7, [("a.txt", "a\n")])
    getattr(world, where)(7, [{"author": "maint", "association": "OWNER", "body": before + SECRET}])
    world.publish()
    fake_jury.set(chain=["codex"], peers={"codex": {"verdict": "approve", "summary": "MERGE: fine.", "findings": []}})
    fake_jev.set(answers={"verdict": {"choice": "MERGE", "confidence": 0.95, "probabilities": {"MERGE": 0.95}}})
    found = triage_verdict.judge(jury.Run(), config.load(world.repo.path), gather(world, 7), "Adds a.", "+a\n", "",
                                 ["codex"], "claude")
    assert not found.settled and found.by == "rule" and "secret pattern" in found.reason
    assert fake_jury.calls() == [] and fake_jev.calls() == []


def test_a_graphql_error_is_a_failed_call_not_no_threads(world):
    world.pr(7, [("a.txt", "a\n")])
    world.publish()
    world.gh.rule(r"^api graphql", {"errors": [{"message": "rate limited"}]}, first=True)
    with pytest.raises(gh.GhError, match="review threads"):
        gather(world, 7)


def test_path_groups_and_the_protected_gate(world):
    settings = {"paths": {"generated": ["dist/**"], "flagged": [{"glob": "hosted/**", "why": "service boundary"}],
                          "protected": [{"glob": "onboarding/**", "why": "kept in-house", "owners": ["maint"]}]}}
    world.pr(7, [("dist/out.js", "built\n"), ("hosted/api.py", "x\n"), ("onboarding/step.md", "hi\n")])
    world.publish()
    found = gather(world, 7, settings=settings)
    assert [hit["path"] for hit in found["groups"]["generated"]] == ["dist/out.js"]
    assert found["groups"]["flagged"][0]["why"] == "service boundary"
    assert "onboarding/step.md" in found["protected"][0] and "octo is not an owner" in found["protected"][0]
    assert found["size"]["files"] == 2, "generated files are left out of the size"
    assert gather(world, 7, approved=True, settings=settings)["protected"] == []


def test_other_open_prs_on_the_same_files_and_the_hunks_they_share(world):
    world.pr(1, [("app.py", LINES.replace("line 1\n", "LINE ONE\n", 1))], title="Shout line one")
    world.pr(2, [("app.py", LINES.replace("line 30\n", "LINE THIRTY\n", 1))], title="Shout line thirty")
    world.pr(3, [("app.py", LINES.replace("line 1\n", "LINE ONE\n", 1)), ("x.txt", "x\n")], title="Shout, again")
    world.pr(4, [("unrelated.txt", "x\n")])
    world.publish()
    found = gather(world, 1)
    assert found["same_files"] == [{"pr": 2, "title": "Shout line thirty", "files": ["app.py"], "shared": 0, "of": 1},
                                   {"pr": 3, "title": "Shout, again", "files": ["app.py"], "shared": 1, "of": 1}]
    assert found["landed"]["there"] is False
