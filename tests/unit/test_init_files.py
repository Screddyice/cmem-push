"""init: a detected .cmem-push.json and the workflow files, written into another repo and never over a file that is there."""
import json

import pytest

from cmem_push import CmemError, assets, cli, config
from fakes.install_fakes import only_sandbox_agents, tool_repo  # noqa: F401

WORKFLOWS = ("pr-check.yml", "staging-to-production.yml", "to-staging.yml")
TOOL = ("--tool-repo", "acme/cmem-push", "--tool-ref", "main")  # where the copied workflows fetch the tool from


def init(capsys, repo, *args, tool=TOOL):
    capsys.readouterr()
    code = cli.main(["init", "--repo", str(repo.path), *args, *tool, "--json"])
    return code, json.loads(capsys.readouterr().out)


def files(repo) -> set[str]:
    """Every untracked or changed file in the repo: what init wrote."""
    return set(repo.git("status", "--porcelain", "--untracked-files=all").replace("?? ", "").split())


def with_tests(repo) -> None:
    repo.commit("pyproject.toml", "[tool.pytest.ini_options]\n[tool.ruff]\n", "a python project")


def test_it_writes_what_it_detected_and_the_three_workflows(git_repo, capsys):
    with_tests(git_repo)
    code, out = init(capsys, git_repo)
    assert code == 0 and out["ok"] is True
    written = {".cmem-push.json", *(f".github/workflows/{name}" for name in WORKFLOWS)}
    assert files(git_repo) == written and set(out["written"]) == written and out["kept"] == []
    saved = json.loads((git_repo.path / ".cmem-push.json").read_text())
    assert saved == out["config"] == {"production": "main",
                                      "commands": {"lint": "ruff check .", "test": "python3 -m pytest -q"},
                                      "stage": {"ci_account": "github-actions[bot]"}}, "the workflows' own statuses count"
    assert out["not_found"] == ["e2e"], "a command that was not found is not written as an empty one"
    loaded = config.load(git_repo.path)  # the file it wrote is one the tool accepts
    assert loaded.base == "staging" and loaded.commands.test == "python3 -m pytest -q"
    assert loaded.stage.ci_account == "github-actions[bot]"
    assert git_repo.git("log", "--oneline").count("\n") == 1, "init never commits"


def test_the_base_is_left_to_detection_so_adding_staging_later_needs_no_edit(git_repo, capsys):
    code, out = init(capsys, git_repo, "--no-workflows")
    assert code == 0 and out["config"] == {"production": "main"} and out["not_found"] == ["lint", "test", "e2e"]
    assert "stage" not in out["config"], "no workflow writes a status, so no CI account is trusted"
    assert files(git_repo) == {".cmem-push.json"}
    assert out["branches"]["base"] == "staging" and "base" not in out["config"]


def test_the_schedules_are_only_mentioned_when_a_workflow_file_was_written(git_repo, capsys):
    assert cli.main(["init", "--repo", str(git_repo.path), "--no-workflows"]) == 0
    said = capsys.readouterr().out
    assert "pull request" in said and "schedule" not in said, "no workflow file was written, so no schedule starts"
    assert cli.main(["init", "--repo", str(git_repo.path), *TOOL]) == 0
    said = capsys.readouterr().out
    assert "The two schedules start once the workflow files reach main" in said
    assert "set stage.ci_workflow" in said, "init does not guess which workflow is the repo's CI"


def test_the_copied_workflows_fetch_the_tool_from_the_repo_and_ref_given(git_repo, capsys):
    init(capsys, git_repo, tool=("--tool-repo", "someone/their-fork", "--tool-ref", "release/1.x"))
    for name in WORKFLOWS:
        text = (git_repo.path / ".github" / "workflows" / name).read_text()
        assert "__CMEM_PUSH" not in text
        assert "          repository: someone/their-fork\n          ref: release/1.x\n" in text
        assert text.startswith(f"name: {name.removesuffix('.yml')}\n")


def test_without_the_flags_the_tool_is_fetched_from_where_this_code_came_from(git_repo, tool_repo, capsys, monkeypatch):
    monkeypatch.setattr(assets, "checkout", lambda: tool_repo.path)  # the tool's origin is acme/widget here
    code, out = init(capsys, git_repo, tool=())
    assert code == 0 and out["tool"] == {"repo": "acme/widget", "ref": "main"}
    assert "repository: acme/widget\n" in (git_repo.path / ".github/workflows/to-staging.yml").read_text()


def test_it_stops_before_writing_when_it_cannot_tell_where_the_tool_comes_from(git_repo, capsys, monkeypatch):
    def nowhere():
        raise CmemError("this copy of cmem-push is not a git checkout of the tool", exit_code=2)
    monkeypatch.setattr(assets, "checkout", nowhere)
    code, out = init(capsys, git_repo, tool=())
    assert code == 2 and "--tool-repo" in out["error"] and files(git_repo) == set()
    code, out = init(capsys, git_repo, "--no-workflows", tool=())
    assert code == 0 and files(git_repo) == {".cmem-push.json"}, "the config alone needs no tool repo"
    init(capsys, git_repo)
    code, out = init(capsys, git_repo, tool=())
    assert code == 0 and out["written"] == [], "and neither does a repo that already has every workflow"


def test_git_failing_while_it_looks_for_the_tool_is_blocked_not_a_usage_error(git_repo, capsys, monkeypatch):
    def broken():
        raise CmemError("git not found")
    monkeypatch.setattr(assets, "checkout", broken)
    code, out = init(capsys, git_repo, tool=())
    assert code == 3 and out["error"] == "git not found" and files(git_repo) == set()


@pytest.mark.parametrize("tool", (("--tool-repo", "no-slash"), ("--tool-repo", "a/b c"), ("--tool-repo", "a/b", "--tool-ref", "x y"),
                                  ("--tool-repo", "a/b", "--tool-ref", "main\n      - run: evil"),
                                  ("--tool-repo", "a/b: c", "--tool-ref", "main")))
def test_a_tool_repo_or_ref_that_would_break_the_workflow_file_is_a_usage_error(tool, git_repo, capsys):
    code, out = init(capsys, git_repo, tool=tool)
    assert code == 2 and files(git_repo) == set()


def test_it_never_overwrites_a_file_that_is_already_there(git_repo, capsys):
    mine = {".cmem-push.json": '{"production": "main", "commands": {"test": "make mine"}}\n',
            ".github/workflows/to-staging.yml": "name: my own workflow\n"}
    for name, text in mine.items():
        (git_repo.path / name).parent.mkdir(parents=True, exist_ok=True)
        (git_repo.path / name).write_text(text)
    dangling = git_repo.path / ".github" / "workflows" / "pr-check.yml"
    dangling.symlink_to(git_repo.path / "not-there.yml")  # a link to nowhere is still someone's file
    code, out = init(capsys, git_repo)
    assert code == 0 and out["written"] == [".github/workflows/staging-to-production.yml"]
    assert [kept["path"] for kept in out["kept"]] == [".cmem-push.json", ".github/workflows/pr-check.yml",
                                                      ".github/workflows/to-staging.yml"]
    assert all((git_repo.path / name).read_text() == text for name, text in mine.items())
    assert dangling.is_symlink() and not dangling.exists() and out["config"] is None
    code, again = init(capsys, git_repo)
    assert code == 0 and again["written"] == [] and len(again["kept"]) == 4


def test_a_file_where_a_folder_has_to_go_is_blocked_and_left_alone(git_repo, capsys):
    (git_repo.path / ".github").write_text("not a folder\n")
    code, out = init(capsys, git_repo)
    assert code == 3 and "cannot write" in out["error"]
    assert (git_repo.path / ".github").read_text() == "not a folder\n"
    (git_repo.path / ".github").unlink()
    (git_repo.path / ".github").mkdir()
    (git_repo.path / ".github" / "workflows").write_text("a file where the folder goes\n")
    code, out = init(capsys, git_repo)
    assert code == 3 and "is not a folder" in out["error"]


def test_an_install_without_its_templates_is_blocked_and_writes_nothing(git_repo, capsys, monkeypatch, tmp_path):
    monkeypatch.setattr(assets, "ROOT", tmp_path)
    code, out = init(capsys, git_repo)
    assert code == 3 and "has no recipes folder" in out["error"] and files(git_repo) == set()
    (tmp_path / "recipes").mkdir()
    code, out = init(capsys, git_repo)
    assert code == 3 and "has no templates folder" in out["error"] and files(git_repo) == set()


def test_branches_says_two_branches_when_staging_exists_and_writes_nothing(git_repo, capsys):
    code, out = init(capsys, git_repo, "--branches")
    assert code == 0 and files(git_repo) == set()
    assert out["branches"] == {"model": "two", "base": "staging", "production": "main", "add_staging": None}


def test_branches_prints_the_one_command_that_adds_staging_and_never_runs_it(git_repo, capsys):
    git_repo.git("push", "-q", "origin", ":staging")
    git_repo.git("fetch", "-q", "--prune", "origin")
    code, out = init(capsys, git_repo, "--branches")
    assert code == 0 and files(git_repo) == set()
    assert out["branches"] == {"model": "one", "base": "main", "production": "main",
                               "add_staging": "git push origin origin/main:refs/heads/staging"}
    assert git_repo.git("ls-remote", "origin", "refs/heads/staging") == "", "init never creates a branch"
    assert cli.main(["init", "--repo", str(git_repo.path), "--branches"]) == 0
    said = capsys.readouterr().out
    assert "one branch" in said and "git push origin origin/main:refs/heads/staging" in said


def test_the_text_output_lists_each_file_and_what_to_do_next(git_repo, capsys):
    with_tests(git_repo)
    (git_repo.path / ".github" / "workflows").mkdir(parents=True)
    (git_repo.path / ".github" / "workflows" / "to-staging.yml").write_text("mine\n")
    assert cli.main(["init", "--repo", str(git_repo.path), *TOOL]) == 0
    said = capsys.readouterr().out
    assert "wrote .cmem-push.json" in said and "wrote .github/workflows/pr-check.yml" in said
    assert "kept .github/workflows/to-staging.yml: it was already there" in said
    assert "not found: e2e" in said and "two branches" in said and "pull request" in said
