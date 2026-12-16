"""What config finds without being told: the base branch, the commands, the tools and the environment."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cmem_push import CmemError, config


def detected(git_repo):
    """The three commands that are looked for in the repo, without the settings added beside them later."""
    commands = config.load(git_repo.path).commands
    return {name: commands[name] for name in ("lint", "test", "e2e")}


def test_package_json_scripts_that_are_not_an_object_are_a_config_error(git_repo):
    (git_repo.path / "package.json").write_text('{"scripts": null}')
    with pytest.raises(config.ConfigError) as caught:
        config.load(git_repo.path)
    assert caught.value.exit_code == 2 and "package.json" in str(caught.value)


def test_a_broken_package_json_is_not_read_when_every_command_is_set(git_repo):
    (git_repo.path / "package.json").write_text("{broken")
    commands = {"lint": "", "test": "tox", "e2e": ""}
    (git_repo.path / ".cmem-push.json").write_text(json.dumps({"commands": commands}))
    assert detected(git_repo) == commands
    del commands["e2e"]
    (git_repo.path / ".cmem-push.json").write_text(json.dumps({"commands": commands}))
    with pytest.raises(config.ConfigError):
        config.load(git_repo.path)


def test_base_is_the_default_branch_without_origin_staging(git_repo):
    git_repo.git("push", "-q", "origin", "--delete", "staging")
    git_repo.git("checkout", "-q", "-b", "trunk")
    git_repo.git("push", "-q", "origin", "trunk")
    git_repo.git("remote", "set-head", "origin", "trunk")
    assert config.load(git_repo.path).base == "trunk"


def test_base_without_origin_head_falls_back_to_the_production_branch(git_repo):
    git_repo.git("push", "-q", "origin", "--delete", "staging")
    git_repo.git("remote", "set-head", "origin", "--delete")
    assert config.load(git_repo.path).base == "main"


def test_commands_detected_from_a_makefile(git_repo):
    (git_repo.path / "Makefile").write_text("lint:\n\truff check .\ntest: lint\n\tpytest\n")
    cfg = config.load(git_repo.path)
    assert (cfg.commands.lint, cfg.commands.test, cfg.commands.e2e) == ("make lint", "make test", "")


def test_commands_detected_from_package_json(git_repo):
    (git_repo.path / "package.json").write_text(json.dumps({"scripts": {"test": "vitest", "e2e": "pw"}}))
    cfg = config.load(git_repo.path)
    assert (cfg.commands.lint, cfg.commands.test, cfg.commands.e2e) == ("", "npm run test", "npm run e2e")


def test_commands_detected_from_pyproject(git_repo):
    (git_repo.path / "pyproject.toml").write_text("[tool.pytest.ini_options]\n[tool.ruff]\n")
    (git_repo.path / "tests" / "e2e").mkdir(parents=True)
    cfg = config.load(git_repo.path)
    assert cfg.commands.lint == "ruff check ."
    assert cfg.commands.test == "python3 -m pytest -q"
    assert cfg.commands.e2e == "python3 -m pytest -q tests/e2e"


def test_a_later_source_is_read_only_when_an_earlier_one_left_a_command_unfound(git_repo):
    (git_repo.path / "Makefile").write_text("lint:\n\truff check .\ntest:\n\tpytest\ne2e:\n\tpytest e2e\n")
    (git_repo.path / "package.json").write_text("{broken")
    (git_repo.path / "pyproject.toml").write_text("not = [toml")
    cfg = config.load(git_repo.path)
    assert (cfg.commands.lint, cfg.commands.test, cfg.commands.e2e) == ("make lint", "make test", "make e2e")
    (git_repo.path / "Makefile").write_text("lint:\n\truff check .\n")
    with pytest.raises(config.ConfigError) as caught:
        config.load(git_repo.path)
    assert "package.json" in str(caught.value)
    (git_repo.path / "package.json").write_text(json.dumps({"scripts": {"test": "vitest", "e2e": "pw"}}))
    cfg = config.load(git_repo.path)
    assert (cfg.commands.lint, cfg.commands.test, cfg.commands.e2e) == ("make lint", "npm run test", "npm run e2e")
    (git_repo.path / "package.json").write_text(json.dumps({"scripts": {"test": "vitest"}}))
    with pytest.raises(config.ConfigError) as caught:
        config.load(git_repo.path)
    assert "pyproject.toml" in str(caught.value)


def test_configured_commands_win_over_detection(git_repo):
    (git_repo.path / "Makefile").write_text("test:\n\tpytest\n")
    (git_repo.path / ".cmem-push.json").write_text(json.dumps({"commands": {"test": "tox"}}))
    assert config.load(git_repo.path).commands.test == "tox"


def test_home_and_channel_follow_the_environment(sandbox, monkeypatch):
    assert config.home() == sandbox / ".cmem-push"
    assert config.channel() == "dev"
    monkeypatch.setenv("CMEM_PUSH_CHANNEL", "staging")
    assert config.channel() == "staging"
    monkeypatch.delenv("CMEM_PUSH_HOME")
    assert config.home() == sandbox / ".cmem-push"
    monkeypatch.setenv("CMEM_PUSH_CHANNEL", "prod")
    with pytest.raises(config.ConfigError):
        config.channel()


def test_home_expands_a_tilde_that_no_shell_expanded(sandbox, monkeypatch):
    monkeypatch.setenv("CMEM_PUSH_HOME", "~/state")
    assert config.home() == sandbox / "state"


def test_devin_override_may_be_a_name_on_the_path_or_a_file(sandbox, monkeypatch):
    bin_dir = sandbox / "bin"
    bin_dir.mkdir()
    tool = bin_dir / "my-devin"
    tool.write_text("#!/bin/sh\n")
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("CMEM_PUSH_DEVIN", "my-devin")
    assert config.devin_bin() == str(tool)
    monkeypatch.setenv("CMEM_PUSH_DEVIN", str(tool))
    assert config.devin_bin() == str(tool)
    monkeypatch.setenv("CMEM_PUSH_DEVIN", str(sandbox / "gone"))
    assert config.devin_bin() == str(sandbox / "gone")  # kept, so doctor can name what is missing


def test_actor_prefers_the_override_then_ci_then_gh(fake_gh, monkeypatch):
    fake_gh.rule(r"^api user$", {"login": "octo"})
    assert config.actor() == "octo"
    monkeypatch.setenv("GITHUB_ACTOR", "ci-bot")
    assert config.actor() == "ci-bot"
    monkeypatch.setenv("CMEM_PUSH_ACTOR", "someone")
    assert config.actor() == "someone"


def test_pyproject_with_a_tool_that_is_not_a_table_is_a_config_error(git_repo):
    (git_repo.path / "pyproject.toml").write_text("tool = 5\n")
    with pytest.raises(config.ConfigError) as caught:
        config.load(git_repo.path)
    assert caught.value.exit_code == 2 and "pyproject.toml" in str(caught.value)


def test_pyproject_e2e_needs_pytest_and_the_e2e_folder(git_repo):
    (git_repo.path / "pyproject.toml").write_text("[tool.pytest.ini_options]\n")
    assert detected(git_repo) == {"lint": "", "test": "python3 -m pytest -q", "e2e": ""}
    (git_repo.path / "tests" / "e2e").mkdir(parents=True)
    (git_repo.path / "pyproject.toml").write_text("[tool.ruff]\n")
    assert detected(git_repo) == {"lint": "ruff check .", "test": "", "e2e": ""}


def test_only_a_real_makefile_target_counts(git_repo):
    """A variable (test := x), a recipe line and a longer name (pretest:) are not the target `test`."""
    (git_repo.path / "Makefile").write_text(
        "test := pytest\nlint:= ruff\npretest:\n\t@echo e2e: later\nall:\n\techo test: done\n")
    assert detected(git_repo) == {"lint": "", "test": "", "e2e": ""}


def test_the_makefile_wins_over_package_json_for_the_same_command(git_repo):
    (git_repo.path / "Makefile").write_text("test:\n\tpytest\n")
    (git_repo.path / "package.json").write_text(json.dumps({"scripts": {"test": "vitest", "lint": "eslint ."}}))
    assert detected(git_repo) == {"lint": "npm run lint", "test": "make test", "e2e": ""}


def test_the_channel_is_the_one_the_code_is_installed_under(sandbox):
    """No CMEM_PUSH_CHANNEL: code under CMEM_PUSH_HOME/channels/<name> is that channel, a checkout is dev."""
    installed = sandbox / ".cmem-push" / "channels" / "production" / "src"
    shutil.copytree(Path(config.__file__).parent, installed / "cmem_push")
    code = "from cmem_push import config, ledger; print(config.channel()); print(ledger.path())"
    clean = {name: value for name, value in os.environ.items() if name != "CMEM_PUSH_CHANNEL"}  # the fixture cleared it; say so here
    done = subprocess.run([sys.executable, "-c", code], env={**clean, "PYTHONPATH": str(installed)},
                          capture_output=True, text=True, timeout=30)
    assert done.stdout.split() == ["production", str(sandbox / ".cmem-push" / "production" / "ledger.db")], done.stderr
    shutil.move(str(sandbox / ".cmem-push" / "channels" / "production"), str(sandbox / ".cmem-push" / "channels" / "prod"))
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30,
                          env={**clean, "PYTHONPATH": str(sandbox / ".cmem-push" / "channels" / "prod" / "src")})
    assert done.returncode != 0 and "unknown channel 'prod'" in done.stderr


def test_jev_and_jury_paths_default_to_the_contract_and_follow_the_overrides(sandbox, monkeypatch):
    assert config.jev_launcher() == sandbox / ".local/bin/jev-mcp"
    assert config.jury_module() == sandbox / ".local/lib/llmjury/provider_review_hook.py"
    monkeypatch.setenv("CMEM_PUSH_JEV", "~/jev")
    monkeypatch.setenv("CMEM_PUSH_JURY_MODULE", "~/jury.py")
    assert (config.jev_launcher(), config.jury_module()) == (sandbox / "jev", sandbox / "jury.py")


def test_jury_python_is_the_one_beside_llmjury_in_the_jurys_own_config(sandbox, monkeypatch):
    council = sandbox / ".config" / "llmjury" / "local-council.json"
    assert config.jury_python() is None  # no config file
    council.parent.mkdir(parents=True)
    for broken in ("{not json", "[]", "{}", '{"llmjury": 5}'):
        council.write_text(broken)
        assert config.jury_python() is None
    council.write_text(json.dumps({"llmjury": "~/venvs/jury/bin/llmjury"}))
    assert config.jury_python() == sandbox / "venvs/jury/bin/python"
    monkeypatch.setenv("CMEM_PUSH_JURY_PYTHON", "~/other/python")
    assert config.jury_python() == sandbox / "other/python"


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read any file")
def test_a_makefile_that_cannot_be_read_is_a_config_error_naming_it(git_repo):
    makefile = git_repo.path / "Makefile"
    makefile.write_text("test:\n\tpytest\n")
    makefile.chmod(0)
    try:
        with pytest.raises(config.ConfigError) as caught:
            config.load(git_repo.path)
    finally:
        makefile.chmod(0o644)
    assert "Makefile" in str(caught.value) and caught.value.exit_code == 2


def test_jury_python_is_none_when_the_jury_config_names_no_folder(sandbox):
    council = sandbox / ".config" / "llmjury" / "local-council.json"
    council.parent.mkdir(parents=True, exist_ok=True)
    council.write_text(json.dumps({"llmjury": "llmjury"}))
    assert config.jury_python() is None


def test_a_devin_override_that_is_a_bare_name_not_on_the_path_is_none(monkeypatch):
    monkeypatch.setenv("CMEM_PUSH_DEVIN", "no-such-devin-binary")
    assert config.devin_bin() is None


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read any file")
def test_a_makefile_that_cannot_be_read_does_not_matter_when_every_command_is_set(git_repo):
    makefile = git_repo.path / "Makefile"
    makefile.write_text("test:\n\tpytest\n")
    makefile.chmod(0)
    commands = {"lint": "", "test": "tox", "e2e": ""}
    (git_repo.path / ".cmem-push.json").write_text(json.dumps({"commands": commands}))
    try:
        assert detected(git_repo) == commands
    finally:
        makefile.chmod(0o644)


@pytest.mark.parametrize("name", ["Makefile", "package.json", "pyproject.toml"])
def test_a_folder_where_a_build_file_should_be_is_a_config_error_not_an_absent_file(git_repo, name):
    (git_repo.path / name).mkdir()
    with pytest.raises(config.ConfigError) as caught:
        config.load(git_repo.path)
    assert name in str(caught.value)


def test_a_detected_base_must_be_a_branch_name_too(git_repo):
    """The remote's default branch becomes a git argument, so it gets the same check as a configured one."""
    git_repo.git("push", "-q", "origin", "--delete", "staging")
    head = git_repo.git("rev-parse", "HEAD").strip()
    git_repo.git("update-ref", "refs/remotes/origin/-x", head)
    git_repo.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/-x")
    with pytest.raises(config.ConfigError) as caught:
        config.load(git_repo.path)
    assert "default branch" in str(caught.value) and "-x" in str(caught.value)


def test_an_empty_npm_script_is_not_a_detected_command(git_repo):
    (git_repo.path / "package.json").write_text(json.dumps({"scripts": {"test": "", "lint": "eslint ."}}))
    found = config.load(git_repo.path).commands
    assert found["lint"] == "npm run lint" and found["test"] == ""


def test_a_git_failure_while_finding_the_default_branch_is_not_read_as_none(git_repo, monkeypatch):
    git_repo.git("push", "-q", "origin", "--delete", "staging")
    real = config.gitio.run

    def run(repo, *args, **kwargs):
        if args[:1] == ("symbolic-ref",):
            return config.gitio.proc.Result(128, "", "fatal: bad ref store")
        return real(repo, *args, **kwargs)
    monkeypatch.setattr(config.gitio, "run", run)
    with pytest.raises(CmemError) as caught:
        config.load(git_repo.path)
    assert "default branch" in str(caught.value)
    assert caught.value.exit_code == 3, "git failing is a blocked run, not a mistake in the config"


def test_a_command_of_only_spaces_is_not_a_command(git_repo):
    """It would switch the test gate off without anyone having written "no tests"."""
    (git_repo.path / "Makefile").write_text("test:\n\tpytest\n")
    (git_repo.path / ".cmem-push.json").write_text(json.dumps({"commands": {"test": "   "}}))
    assert config.load(git_repo.path).commands["test"] == "make test"
