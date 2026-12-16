"""stage moves a pull request onto the base branch when that is where it has to land: one opened
against production, and one stacked on a pull request that just landed."""
import json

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
