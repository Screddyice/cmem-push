"""The version 2 rules a ready pull request still has to pass: the triage verdict, the path rules,
and in a repo with one branch the preflight status for a change to what the database watches."""
import json

import pytest

from cmem_push import config, records, rules, staging

SLUG = "acme/widget"


def cfg(repo, **over):
    loaded = config.load(repo.path)
    for key, value in over.items():
        section, _, name = key.partition("__")
        loaded[section][name] = value
    return loaded


def pr(repo, files, number=7, author="octo", base="staging"):
    """A pushed PR head that changes files, as look() would describe it."""
    repo.git("checkout", "-q", "-b", f"feat/{number}", f"origin/{base}")
    for name, content in files.items():
        (repo.path / name).parent.mkdir(parents=True, exist_ok=True)
        (repo.path / name).write_text(content)
    repo.git("add", ".")
    repo.git("commit", "-q", "-m", f"change {number}")
    sha = repo.git("rev-parse", "HEAD")
    repo.git("push", "-q", "origin", f"HEAD:refs/pull/{number}/head")
    repo.git("checkout", "-q", "main")
    nothing = {"state": None, "description": "", "ignored": [], "reasons": [f"no cmem-push/preflight status on {sha[:8]}"]}
    return {"number": number, "sha": sha, "author": author, "base": base, "preflight": nothing}


VERDICTS = {"SHIP": {"means": "ready", "next": "land"}, "REWORK": {"means": "needs work", "next": "finish"},
            "HOLD": {"means": "wait", "next": "hold"}}


def test_without_the_repos_own_verdicts_no_triage_verdict_is_asked_for(git_repo):
    assert rules.triage(SLUG, cfg(git_repo), {"number": 7}) == []


def test_with_its_own_verdicts_only_a_last_verdict_that_lands_will_do(git_repo):
    (git_repo.path / ".cmem-push.json").write_text('{"triage": {"verdicts": %s, "protected_verdict": "HOLD"}}'
                                                   % json.dumps(VERDICTS))
    loaded = config.load(git_repo.path)
    assert rules.triage(SLUG, loaded, {"number": 7}) == [
        "has no triage verdict, and this repo lands only what triage says to land: run cmem-push triage"]
    records.add_pr_action(SLUG, 7, "a" * 40, "triaged", verdict="SHIP", confidence=0.9)
    assert rules.triage(SLUG, loaded, {"number": 7}) == []
    records.add_pr_action(SLUG, 7, "a" * 40, "landed")  # some other row: the last triage row still counts
    records.add_pr_action(SLUG, 8, "b" * 40, "triaged", verdict="SHIP")
    records.add_pr_action(SLUG, 7, "a" * 40, "triaged", verdict="REWORK")
    assert rules.triage(SLUG, loaded, {"number": 7}) == ["its last triage verdict is REWORK (next: finish), not one that lands"]
    records.add_pr_action(SLUG, 7, "a" * 40, "triaged", verdict="GONE")
    assert rules.triage(SLUG, loaded, {"number": 7}) == ["its last triage verdict is GONE, which this repo's "
                                                         "triage.verdicts no longer names"]


def test_a_verdict_that_does_not_land_does_not_hide_a_forbidden_path(git_repo):
    facts = pr(git_repo, {"LICENSE": "mine now\n"})
    (git_repo.path / ".cmem-push.json").write_text(json.dumps({
        "triage": {"verdicts": VERDICTS, "protected_verdict": "HOLD"},
        "paths": {"forbidden": [{"glob": "LICENSE", "why": "no"}]}}))
    records.add_pr_action(SLUG, 7, facts["sha"], "triaged", verdict="REWORK")
    assert rules.check(git_repo.path, SLUG, config.load(git_repo.path), facts) == [
        "its last triage verdict is REWORK (next: finish), not one that lands",
        "forbidden path (paths.forbidden): LICENSE matches LICENSE: no"]


def test_with_no_path_rule_set_nothing_is_fetched(git_repo):
    git_repo.git("remote", "set-url", "origin", "/nonexistent")
    assert rules.paths_rules(git_repo.path, SLUG, cfg(git_repo), {"number": 7, "sha": "a" * 40}) == []


def test_a_change_to_a_forbidden_path_does_not_land(git_repo):
    facts = pr(git_repo, {"LICENSE": "mine now\n", "ok.txt": "fine\n"})
    loaded = cfg(git_repo, paths__forbidden=[{"glob": "LICENSE", "why": "the licence is not changed by a PR"}])
    assert rules.paths_rules(git_repo.path, SLUG, loaded, facts) == [
        "forbidden path (paths.forbidden): LICENSE matches LICENSE: the licence is not changed by a PR"]
    assert rules.paths_rules(git_repo.path, SLUG, loaded, pr(git_repo, {"ok.txt": "fine\n"}, number=8)) == []


def test_a_protected_path_lands_from_an_owner_or_once_the_pull_request_is_approved(git_repo):
    facts = pr(git_repo, {"ci/deploy.yml": "steps\n"})
    loaded = cfg(git_repo, paths__protected=[{"glob": "ci/**", "why": "release machinery", "owners": ["boss"]}])
    refused = rules.paths_rules(git_repo.path, SLUG, loaded, facts)
    assert len(refused) == 1 and refused[0].startswith("protected path (paths.protected): ci/deploy.yml matches ci/**")
    assert "octo is not an owner" in refused[0]
    assert rules.paths_rules(git_repo.path, SLUG, loaded, {**facts, "author": "Boss"}) == []
    records.add_pr_action(SLUG, 7, facts["sha"], "approved", note="boss said yes")
    assert rules.paths_rules(git_repo.path, SLUG, loaded, facts) == []


@pytest.mark.parametrize("later", ["triaged", "finished", "skipped", "incident"])
def test_an_approval_stands_until_a_row_that_gives_another_state(git_repo, later):
    facts = pr(git_repo, {"ci/deploy.yml": "steps\n"})
    loaded = cfg(git_repo, paths__protected=[{"glob": "ci/**", "why": "release machinery", "owners": ["boss"]}])
    records.add_pr_action(SLUG, 7, facts["sha"], later)
    assert len(rules.paths_rules(git_repo.path, SLUG, loaded, facts)) == 1, "nothing approved it yet"
    records.add_pr_action(SLUG, 7, facts["sha"], "approved", note="boss said yes")
    records.add_pr_action(SLUG, 7, facts["sha"], later)
    records.add_pr_action(SLUG, 8, "b" * 40, "blocked")  # another pull request's row says nothing about this one
    assert rules.paths_rules(git_repo.path, SLUG, loaded, facts) == []
    for action in ("blocked", "held", "landed", "closed"):
        records.add_pr_action(SLUG, 7, facts["sha"], action)
        assert len(rules.paths_rules(git_repo.path, SLUG, loaded, facts)) == 1, f"{action} ends the approval"
        records.add_pr_action(SLUG, 7, facts["sha"], "approved")


def test_an_approval_counts_only_for_the_commit_it_was_given_on(git_repo):
    first = pr(git_repo, {"ci/deploy.yml": "steps\n"})
    loaded = cfg(git_repo, paths__protected=[{"glob": "ci/**", "why": "release machinery", "owners": ["boss"]}])
    records.add_pr_action(SLUG, 7, first["sha"], "approved", note="boss said yes")
    records.add_pr_action(SLUG, 7, first["sha"], "triaged", verdict="MERGE")
    assert rules.check(git_repo.path, SLUG, loaded, first) == []
    git_repo.git("checkout", "-q", "feat/7")
    moved = {**first, "sha": git_repo.commit("ci/deploy.yml", "other steps\n", "pushed after the approval")}
    git_repo.git("push", "-q", "origin", "HEAD:refs/pull/7/head")
    refused = rules.check(git_repo.path, SLUG, loaded, moved)
    assert len(refused) == 2 and refused[0].startswith("protected path (paths.protected): ci/deploy.yml")
    assert refused[1] == (f"its approval was given on {first['sha'][:8]}, not on its head {moved['sha'][:8]}: "
                          "an owner has to approve it again")
    assert rules.check(git_repo.path, SLUG, loaded, {**moved, "author": "boss"}) == [], "an owner needs no approval"
    records.add_pr_action(SLUG, 7, moved["sha"], "approved")
    assert rules.check(git_repo.path, SLUG, loaded, moved) == []


def test_an_approval_that_names_no_commit_does_not_count(git_repo):
    facts = pr(git_repo, {"ci/deploy.yml": "steps\n"})
    loaded = cfg(git_repo, paths__protected=[{"glob": "ci/**", "why": "release machinery", "owners": ["boss"]}])
    records.add_pr_action(SLUG, 7, "", "approved")
    refused = rules.check(git_repo.path, SLUG, loaded, facts)
    assert len(refused) == 2 and refused[1] == (
        f"its approval was given on no named commit, not on its head {facts['sha'][:8]}: an owner has to approve it again")


def test_a_head_that_is_not_the_checked_commit_is_refused_before_its_files_are_read(git_repo):
    facts = pr(git_repo, {"LICENSE": "x\n"})
    loaded = cfg(git_repo, paths__forbidden=[{"glob": "LICENSE", "why": "no"}])
    assert rules.paths_rules(git_repo.path, SLUG, loaded, {**facts, "sha": "a" * 40}) == [
        f"its head moved to {facts['sha'][:8]} after it was checked"]


def test_with_one_branch_a_change_to_what_the_database_watches_needs_the_preflight_status(git_repo):
    facts = pr(git_repo, {"migrations/0002_more.sql": "select 1;\n"}, base="main")
    loaded = cfg(git_repo, database__watch=["migrations/**"])
    loaded["base"] = "main"  # one branch: the base is production
    assert rules.paths_rules(git_repo.path, SLUG, loaded, facts) == [
        f"changes what the database watches (migrations/0002_more.sql) and has no cmem-push/preflight status on {facts['sha'][:8]}: "
        "run cmem-push preflight --pr 7"]
    passed = {**facts, "preflight": {**facts["preflight"], "state": "success", "reasons": []}}
    assert rules.paths_rules(git_repo.path, SLUG, loaded, passed) == []
    failed = {**facts, "preflight": {**facts["preflight"], "state": "failure", "reasons": [
        f"cmem-push/preflight is failure on {facts['sha'][:8]} (2 blocking)"]}}
    assert rules.paths_rules(git_repo.path, SLUG, loaded, failed) == [
        f"changes what the database watches (migrations/0002_more.sql) and cmem-push/preflight is failure on {facts['sha'][:8]} (2 blocking)"]
    other = pr(git_repo, {"docs.txt": "words\n"}, number=8, base="main")
    assert rules.paths_rules(git_repo.path, SLUG, loaded, other) == []


def test_with_two_branches_preflight_is_promotes_business_not_the_pull_requests(git_repo):
    facts = pr(git_repo, {"migrations/0002_more.sql": "select 1;\n"})
    assert rules.paths_rules(git_repo.path, SLUG, cfg(git_repo, database__watch=["migrations/**"]), facts) == []


def test_look_reads_the_preflight_status_with_the_same_trust_as_the_review(fake_gh):
    sha = "a" * 40
    fake_gh.rule(rf"commits/{sha}/statuses", [
        {"context": "cmem-push/preflight", "state": "success", "description": "", "creator": {"login": "boss"}},
        {"context": "cmem-push/review", "state": "success", "description": "", "creator": {"login": "boss"}}])
    fake_gh.rule(rf"commits/{sha}/check-runs", {"total_count": 0, "check_runs": []})
    listed = {"number": 7, "title": "t", "isDraft": False, "labels": [], "baseRefName": "main", "headRefName": "f",
              "headRefOid": sha, "mergeable": "MERGEABLE"}
    trusted, other = (staging.look(SLUG, listed, trust) for trust in (lambda login, context: login == "boss",
                                                                      lambda login, context: False))
    staging.judge([(trusted, "main"), (other, "main")])
    assert trusted["preflight"]["state"] == "success"
    assert other["preflight"]["state"] is None and other["preflight"]["ignored"] == ["boss"]
