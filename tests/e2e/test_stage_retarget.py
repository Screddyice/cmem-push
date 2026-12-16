"""stage moves a pull request onto the base branch when that is where it has to land: one opened
against production, and one stacked on a pull request that just landed."""
import json

import pytest

from fakes.stage_fakes import hub  # noqa: F401

SLUG = "acme/widget"


def stage(run_cli, hub, *more):
    code, out, err = run_cli("stage", "--repo", hub.repo.path, "--json", *more)
    return code, json.loads(out), err


def test_a_ready_pull_request_opened_against_production_is_retargeted_then_landed(run_cli, hub):
    sha = hub.open(1, base="main")
    code, found, err = stage(run_cli, hub)
    assert code == 0, err
    assert [(pr["number"], pr["sha"]) for pr in found["landed"]] == [(1, sha)] and found["retargeted"] == [1]
    assert [call["argv"] for call in hub.calls(r"^pr edit")] == [["pr", "edit", "1", "--repo", SLUG, "--base", "staging"]]
    assert hub.pr(1)["base"] == "staging" and hub.tip("staging") == found["landed"][0]["commit"]
    assert hub.tip("main") != hub.tip("staging"), "nothing went to production"
    order = [call["argv"][1] for call in hub.calls(r"^pr (edit|merge) 1 ")]
    assert order == ["edit", "merge"]


def test_a_dry_run_says_it_would_be_retargeted_and_changes_nothing(run_cli, hub):
    hub.open(1, base="main")
    code, found, err = stage(run_cli, hub, "--dry-run")
    assert code == 0 and [(pr["number"], pr["retarget"]) for pr in found["ready"]] == [(1, True)]
    assert "would land  #1 Change 1" in err and "once it is retargeted to staging" in err
    assert hub.calls(r"^pr edit") == [] and hub.pr(1)["base"] == "main"


def test_one_that_is_not_ready_is_left_on_the_branch_its_author_chose(run_cli, hub):
    hub.open(1, base="main", review=None)
    code, found, _ = stage(run_cli, hub)
    assert code == 0 and hub.calls(r"^pr edit") == [] and hub.pr(1)["base"] == "main"
    assert found["skipped"][0]["reasons"][0].startswith("no cmem-push/review status on")


def test_with_retargeting_off_it_is_skipped_for_its_target(run_cli, hub):
    (hub.repo.path / ".cmem-push.json").write_text(json.dumps({"stage": {"retarget": False}}))
    hub.open(1, base="main")
    code, found, _ = stage(run_cli, hub)
    assert code == 0 and found["landed"] == [] and hub.calls(r"^pr edit") == []
    assert found["skipped"][0]["reasons"] == ["targets main, not staging"]


def test_one_that_conflicts_with_staging_once_it_is_there_is_skipped_and_says_it_was_moved(run_cli, hub):
    hub.open(1, files={"README.md": "one\n"})
    hub.open(2, base="main", files={"README.md": "two\n"})
    code, found, _ = stage(run_cli, hub)
    assert code == 0 and [pr["number"] for pr in found["landed"]] == [1]
    assert found["skipped"][0]["reasons"] == ["was retargeted to staging", "conflicts with staging: left for resolve"]
    assert hub.pr(2)["base"] == "staging" and hub.pr(2)["state"] == "OPEN"


def test_a_stack_lands_bottom_up_in_one_run_when_merges_keep_the_commits(run_cli, hub):
    one = hub.open(1, files={"a.txt": "one\n"})
    two = hub.open(2, base="feat/1", files={"a.txt": "one\ntwo\n"})
    three = hub.open(3, base="feat/2", files={"b.txt": "three\n"})
    code, found, err = stage(run_cli, hub)
    assert code == 0, err
    assert [(pr["number"], pr["sha"]) for pr in found["landed"]] == [(1, one), (2, two), (3, three)]
    assert found["retargeted"] == [2, 3] and found["skipped"] == []
    did = [(call["argv"][1], call["argv"][2]) for call in hub.calls(r"^pr (edit|merge) ")]
    assert did == [("merge", "1"), ("edit", "2"), ("merge", "2"), ("edit", "3"), ("merge", "3")]
    assert hub.repo.git("show", f"{hub.tip('staging')}:a.txt", cwd=hub.repo.origin) == "one\ntwo"


def test_a_stacked_pull_request_github_will_not_retarget_is_skipped_and_the_rest_lands(run_cli, hub):
    hub.open(1)
    hub.open(2, base="feat/1")
    hub.open(3)
    hub.set(fail=[{"match": r"^pr edit 2 ", "stderr": "GraphQL: Cannot change the base branch of a closed pull request"}])
    code, found, _ = stage(run_cli, hub)
    assert code == 0 and [pr["number"] for pr in found["landed"]] == [1, 3]
    assert found["skipped"][0]["reasons"] == ["GitHub refused to retarget it to staging: GraphQL: Cannot change "
                                              "the base branch of a closed pull request"]


PROTECTED = {"paths": {"protected": [{"glob": "infra/**", "why": "production settings", "owners": ["maria"]}]}}


def rules(hub, **more):
    (hub.repo.path / ".cmem-push.json").write_text(json.dumps({**PROTECTED, **more}))


def into_main(hub, number, **over):
    """A pull request cut from staging, as a contributor who works there opens it, but against main."""
    sha = hub.open(number, **over)
    prs = hub.state()["prs"]
    prs[str(number)]["base"] = "main"
    hub.set(prs=prs)
    return sha


def both(run_cli, hub):
    """(the dry run's report, then the real run's), after checking that the dry run moved nothing."""
    before = hub.state()["prs"]
    _, planned, _ = stage(run_cli, hub, "--dry-run")
    assert hub.calls(r"^pr edit") == [] and hub.state()["prs"] == before
    code, found, err = stage(run_cli, hub)
    assert code == 0, err
    return planned, found


def test_what_staging_holds_and_production_does_not_is_no_change_of_the_one_that_is_moved(run_cli, hub):
    rules(hub)
    hub.open(1, files={"infra/prod.txt": "by the owner\n"}, author="maria")
    assert [pr["number"] for pr in stage(run_cli, hub)[1]["landed"]] == [1]
    sha = into_main(hub, 2)  # against main its diff also holds infra/prod.txt
    planned, found = both(run_cli, hub)
    assert [(pr["number"], pr["retarget"]) for pr in planned["ready"]] == [(2, True)] and planned["skipped"] == []
    assert [(pr["number"], pr["sha"]) for pr in found["landed"]] == [(2, sha)] and found["skipped"] == []


def test_a_protected_change_only_staging_can_show_holds_it_and_it_is_not_moved(run_cli, hub):
    main_has = hub.repo.git("show", "origin/main:README.md") + "\n"
    rules(hub, paths={"protected": [{"glob": "README.md", "why": "the front page", "owners": ["maria"]}]})
    hub.open(1, files={"README.md": "by the owner\n"}, author="maria")
    assert [pr["number"] for pr in stage(run_cli, hub)[1]["landed"]] == [1]
    into_main(hub, 2, files={"README.md": main_has, "b.txt": "b\n"})  # takes it back: main sees only b.txt
    planned, found = both(run_cli, hub)
    for report in (planned, found):
        assert report["ready"] == [] and report["landed"] == []
        (reason,) = report["skipped"][0]["reasons"]
        assert reason.startswith("protected path (paths.protected): README.md") and "octo is not an owner" in reason
    assert hub.calls(r"^pr edit") == [] and hub.pr(2)["base"] == "main"


def only_on_main(hub, files):
    """A commit on main that staging does not have."""
    hub.repo.git("checkout", "-q", "main")
    for name, content in files.items():
        hub.repo.commit(name, content, "straight to main")
    hub.repo.git("push", "-q", "origin", "main")


def test_a_conflict_with_production_alone_does_not_hold_it(run_cli, hub):
    sha = into_main(hub, 1, files={"a.txt": "theirs\n"})
    only_on_main(hub, {"a.txt": "main's\n"})
    planned, found = both(run_cli, hub)
    assert [(pr["number"], pr["retarget"]) for pr in planned["ready"]] == [(1, True)] and planned["skipped"] == []
    assert [(pr["number"], pr["sha"]) for pr in found["landed"]] == [(1, sha)] and found["retargeted"] == [1]


def test_one_that_conflicts_with_both_branches_is_not_moved(run_cli, hub):
    hub.open(1, files={"a.txt": "staging's\n"})
    hub.open(2, base="main", files={"a.txt": "theirs\n"})
    only_on_main(hub, {"a.txt": "main's\n"})
    assert [pr["number"] for pr in stage(run_cli, hub)[1]["landed"]] == [1]
    planned, found = both(run_cli, hub)
    assert planned["skipped"][0]["reasons"] == found["skipped"][0]["reasons"] == ["conflicts with staging: left for resolve"]
    assert hub.calls(r"^pr edit") == [] and hub.pr(2)["base"] == "main"


def test_a_dry_run_sees_the_conflict_the_real_run_meets_once_it_is_moved(run_cli, hub):
    hub.open(1, files={"a.txt": "staging's\n"})
    assert [pr["number"] for pr in stage(run_cli, hub)[1]["landed"]] == [1]
    hub.open(2, base="main", files={"a.txt": "theirs\n"})
    planned, found = both(run_cli, hub)
    assert planned["ready"] == [] and planned["skipped"][0]["reasons"] == ["conflicts with staging: left for resolve"]
    assert found["skipped"][0]["reasons"] == ["was retargeted to staging", "conflicts with staging: left for resolve"]
    assert found["landed"] == [] and hub.pr(2)["state"] == "OPEN"


@pytest.mark.parametrize("said, moved", [("UNKNOWN", False), ("MERGEABLE", True)])
def test_what_github_says_never_lands_one_that_conflicts_with_staging(run_cli, hub, said, moved):
    """Not decided yet: git is asked, and it stays where it is. Wrong even after the move: the merge itself fails."""
    hub.open(1, files={"a.txt": "staging's\n"})
    assert [pr["number"] for pr in stage(run_cli, hub)[1]["landed"]] == [1]
    hub.open(2, base="main", files={"a.txt": "theirs\n"}, mergeable=said)
    tip = hub.tip("staging")
    code, found, err = stage(run_cli, hub)
    assert code == 0, err
    assert found["landed"] == [] and hub.pr(2)["state"] == "OPEN" and hub.tip("staging") == tip
    assert (found["retargeted"] == [2]) is moved
    (reason,) = found["skipped"][0]["reasons"]
    assert reason.startswith("GitHub refused the merge") if moved else reason == "conflicts with staging: left for resolve"


def test_the_path_rules_are_read_again_against_the_base_it_was_moved_to(run_cli, hub):
    """A squash leaves the parent's own commits out of staging, and nothing can restack a fork's branch. So
    once it is moved, the child also brings the parent's commits, which its old base did not show."""
    rules(hub, merge={"method": "squash"})
    hub.open(1, files={"infra/prod.txt": "by the owner\n"}, author="maria")
    hub.open(2, base="feat/1", fork=True)
    code, found, err = stage(run_cli, hub)
    assert code == 0, err
    assert [pr["number"] for pr in found["landed"]] == [1] and found["retargeted"] == [2]
    moved, why = found["skipped"][0]["reasons"]
    assert moved == "was retargeted to staging" and why.startswith("protected path (paths.protected): infra/prod.txt")
