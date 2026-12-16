"""End to end: the real CLI sets a throwaway repo up, and a second run changes nothing."""
import json

from cmem_push import ledger


def test_init_through_the_real_cli_then_again(run_cli, git_repo):
    git_repo.commit("Makefile", "test:\n\tpytest -q\n", "a makefile")
    tool = ("--tool-repo", "acme/cmem-push", "--tool-ref", "main")
    code, out, err = run_cli("init", *tool, cwd=git_repo.path)
    assert code == 0, err
    assert "wrote .cmem-push.json" in out and "two branches" in out
    assert json.loads((git_repo.path / ".cmem-push.json").read_text()) == {"production": "main",
                                                                          "commands": {"test": "make test"}}
    workflow = (git_repo.path / ".github" / "workflows" / "to-staging.yml").read_text()
    assert "repository: acme/cmem-push" in workflow and "python -P -m cmem_push stage" in workflow
    before = git_repo.git("status", "--porcelain", "--untracked-files=all")

    code, out, err = run_cli("init", *tool, "--json", cwd=git_repo.path)
    again = json.loads(out)
    assert code == 0 and again["written"] == [] and len(again["kept"]) == 4
    assert git_repo.git("status", "--porcelain", "--untracked-files=all") == before

    code, out, _ = run_cli("status", "--json", cwd=git_repo.path)  # the config init wrote is one every command accepts
    assert code == 0 and json.loads(out)["repo"] == "acme/widget"
    runs = ledger.recent_runs(command="init")
    assert [run["outcome"] for run in runs] == ["ok", "ok"]
    assert runs[0]["detail"]["kept"] == 4 and [step["name"] for step in runs[1]["detail"]["steps"]] == ["detect", "write"]


def test_init_outside_a_repo_is_a_usage_error(run_cli, tmp_path):
    code, out, err = run_cli("init", "--json", cwd=tmp_path)
    assert code == 2 and "not a git repository" in json.loads(out)["error"]
    assert list(tmp_path.iterdir()) == []
