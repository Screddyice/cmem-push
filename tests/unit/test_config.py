import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cmem_push import CmemError

from cmem_push import config


def detected(git_repo):
    """The three commands that are looked for in the repo, without the settings added beside them later."""
    commands = config.load(git_repo.path).commands
    return {name: commands[name] for name in ("lint", "test", "e2e")}


def test_defaults_for_every_key(git_repo):
    cfg = config.load(git_repo.path)
    assert cfg.repo == git_repo.path
    assert (cfg.base, cfg.production) == ("staging", "main")
    assert (cfg.commands.lint, cfg.commands.test, cfg.commands.e2e) == ("", "", "")
    assert (cfg.limits.diff_bytes, cfg.limits.files) == (35000, 50)
    assert (cfg.review.threshold, cfg.review.max_rounds) == (0.8, 3)
    assert (cfg.review.author, cfg.review.hosted, cfg.review.trusted_reviewers) == ("claude", True, [])
    assert cfg.review.reviewers == {}
    assert (cfg.database.engine, cfg.database.migrations) == ("sqlite", "migrations")
    assert (cfg.database.seed, cfg.database.data_checks) == ("", [])
    assert cfg.database.staging_url_env == "STAGING_DATABASE_URL"
    assert cfg.database.production_url_env == "PRODUCTION_DATABASE_URL"
    assert (cfg.deploy.staging, cfg.deploy.production) == ("", "")
    assert (cfg.deploy.smoke.staging, cfg.deploy.smoke.production) == ("", "")
    assert cfg["review"]["threshold"] == 0.8 and json.dumps(cfg)


def test_file_values_merge_over_the_defaults(git_repo):
    (git_repo.path / ".cmem-push.json").write_text(json.dumps(
        {"base": "develop", "review": {"threshold": 0.9}, "commands": {"test": "make t"}}))
    cfg = config.load(git_repo.path)
    assert cfg.base == "develop" and cfg.commands.test == "make t"
    assert (cfg.review.threshold, cfg.review.max_rounds) == (0.9, 3)


@pytest.mark.parametrize("text", ["{nope", "[1, 2]", '{"review": 5}'])
def test_invalid_config_is_a_usage_error_naming_the_file(git_repo, text):
    (git_repo.path / ".cmem-push.json").write_text(text)
    with pytest.raises(config.ConfigError) as caught:
        config.load(git_repo.path)
    assert caught.value.exit_code == 2 and ".cmem-push.json" in str(caught.value)


@pytest.mark.parametrize("data, named", [
    ({"production": {"x": 1}}, '"production" must be a string'),
    ({"review": {"threshold": "high"}}, '"review.threshold" must be a number'),
    ({"review": {"threshold": True}}, '"review.threshold" must be a number'),
    ({"review": {"hosted": "false"}}, '"review.hosted" must be true or false'),
    ({"review": {"trusted_reviewers": "octo"}}, '"review.trusted_reviewers" must be a list'),
    ({"review": {"reviewers": ["devin"]}}, '"review.reviewers" must be an object'),
    ({"limits": {"files": None}}, '"limits.files" must be a whole number'),
    ({"limits": {"files": 2.5}}, '"limits.files" must be a whole number'),
    ({"limits": {"files": True}}, '"limits.files" must be a whole number'),
    ({"commands": {"test": 5}}, '"commands.test" must be a string'),
    ({"deploy": {"smoke": {"staging": []}}}, '"deploy.smoke.staging" must be a string'),
    ({"base": "--output=/tmp/x"}, '"base" must be a branch name'),
    ({"base": "two words"}, '"base" must be a branch name'),
    ({"base": "HEAD~1"}, '"base" must be a branch name'),
    ({"base": "a..b"}, '"base" must be a branch name'),
    ({"base": "@{u}"}, '"base" must be a branch name'),
    ({"production": "main:staging"}, '"production" must be a branch name'),
    ({"production": "main^"}, '"production" must be a branch name'),
    ({"production": "@"}, '"production" must be a branch name'),
    ({"production": "HEAD"}, '"production" must be a branch name'),
    ({"base": ".hidden"}, '"base" must be a branch name'),
    ({"base": "main.lock"}, '"base" must be a branch name'),
    ({"production": ""}, '"production" must be a branch name'),
    ({"review": {"threshold": 0}}, '"review.threshold" must be above 0 and at most 1'),
    ({"review": {"threshold": -1}}, '"review.threshold" must be above 0 and at most 1'),
    ({"review": {"threshold": 1.5}}, '"review.threshold" must be above 0 and at most 1'),
    ({"review": {"max_rounds": 0}}, '"review.max_rounds" must be 1 or more'),
    ({"limits": {"diff_bytes": 0}}, '"limits.diff_bytes" must be 1 or more'),
    ({"limits": {"files": -3}}, '"limits.files" must be 1 or more'),
    ({"review": {"trusted_reviewers": ["octo", ""]}}, '"review.trusted_reviewers" must be a list of names'),
    ({"review": {"trusted_reviewers": [5]}}, '"review.trusted_reviewers" must be a list of names'),
    ({"database": {"data_checks": [None]}}, '"database.data_checks" must be a list of names'),
])
def test_a_value_of_the_wrong_type_is_a_config_error_naming_the_key(git_repo, data, named):
    (git_repo.path / ".cmem-push.json").write_text(json.dumps(data))
    with pytest.raises(config.ConfigError) as caught:
        config.load(git_repo.path)
    assert caught.value.exit_code == 2
    assert ".cmem-push.json" in str(caught.value) and named in str(caught.value)


def test_a_whole_number_threshold_and_keys_from_later_parts_are_accepted(git_repo):
    (git_repo.path / ".cmem-push.json").write_text(json.dumps(
        {"review": {"threshold": 1, "extra": "kept", "reviewers": {"devin": "finds races"}}, "later": {"a": [1]}}))
    cfg = config.load(git_repo.path)
    assert cfg.review.threshold == 1 and cfg.review.extra == "kept" and cfg.later.a == [1]
    assert cfg.review.reviewers == {"devin": "finds races"}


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


def test_base_without_origin_head_falls_back_to_production(git_repo):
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


@pytest.mark.parametrize("number", ["NaN", "Infinity", "-Infinity"])
def test_a_threshold_that_is_not_a_real_number_is_a_config_error(git_repo, number):
    """Python's JSON reader takes these. -Infinity would let every score pass the review gate."""
    (git_repo.path / ".cmem-push.json").write_text('{"review": {"threshold": %s}}' % number)
    with pytest.raises(config.ConfigError) as caught:
        config.load(git_repo.path)
    assert caught.value.exit_code == 2 and "review.threshold" in str(caught.value)


def test_a_key_that_is_not_there_is_an_error_not_none(git_repo):
    """cfg.review.treshold read as None would switch a gate off without a word."""
    cfg = config.load(git_repo.path)
    with pytest.raises(AttributeError):
        cfg.review.treshold
    with pytest.raises(AttributeError):
        cfg.nope


def test_one_load_cannot_change_the_defaults_of_the_next(git_repo):
    first = config.load(git_repo.path)
    first.review.trusted_reviewers.append("mallory")
    first.database.data_checks.append("x")
    first.deploy.smoke["staging"] = "true"
    again = config.load(git_repo.path)
    assert again.review.trusted_reviewers == [] and again.database.data_checks == []
    assert again.deploy.smoke.staging == ""


def test_repo_is_the_root_even_when_loaded_from_a_subdirectory(git_repo):
    sub = git_repo.path / "a" / "b"
    sub.mkdir(parents=True)
    assert config.load(sub).repo == git_repo.path


def test_the_smallest_limits_that_still_gate_are_accepted(git_repo):
    (git_repo.path / ".cmem-push.json").write_text(json.dumps(
        {"review": {"max_rounds": 1}, "limits": {"diff_bytes": 1, "files": 1}}))
    cfg = config.load(git_repo.path)
    assert (cfg.review.max_rounds, cfg.limits.diff_bytes, cfg.limits.files) == (1, 1, 1)


def test_a_config_file_that_cannot_be_read_is_a_config_error(git_repo):
    (git_repo.path / ".cmem-push.json").mkdir()
    with pytest.raises(config.ConfigError) as caught:
        config.load(git_repo.path)
    assert caught.value.exit_code == 2 and ".cmem-push.json" in str(caught.value)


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
    done = subprocess.run([sys.executable, "-c", code], env={**os.environ, "PYTHONPATH": str(installed)},
                          capture_output=True, text=True, timeout=30)
    assert done.stdout.split() == ["production", str(sandbox / ".cmem-push" / "production" / "ledger.db")], done.stderr
    shutil.move(str(sandbox / ".cmem-push" / "channels" / "production"), str(sandbox / ".cmem-push" / "channels" / "prod"))
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30,
                          env={**os.environ, "PYTHONPATH": str(sandbox / ".cmem-push" / "channels" / "prod" / "src")})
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


def test_branch_names_with_slashes_dots_and_dashes_are_accepted(git_repo):
    (git_repo.path / ".cmem-push.json").write_text(json.dumps({"base": "release/1.2-next", "production": "main"}))
    assert config.load(git_repo.path)["base"] == "release/1.2-next"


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


@pytest.mark.parametrize("name", ["FETCH_HEAD", "ORIG_HEAD", "MERGE_HEAD", "CHERRY_PICK_HEAD"])
@pytest.mark.parametrize("key", ["base", "production"])
def test_a_name_git_reads_as_a_pseudo_ref_is_not_a_branch(git_repo, key, name):
    (git_repo.path / ".cmem-push.json").write_text(json.dumps({key: name}))
    with pytest.raises(config.ConfigError):
        config.load(git_repo.path)


@pytest.mark.parametrize("reviewers", [{"devin": 42}, {"devin": ""}, {"devin": {"good": "at"}}, {"": "fast"}])
def test_reviewer_descriptions_must_be_text(git_repo, reviewers):
    (git_repo.path / ".cmem-push.json").write_text(json.dumps({"review": {"reviewers": reviewers}}))
    with pytest.raises(config.ConfigError) as caught:
        config.load(git_repo.path)
    assert "review.reviewers" in str(caught.value)


def test_an_empty_npm_script_is_not_a_detected_command(git_repo):
    (git_repo.path / "package.json").write_text(json.dumps({"scripts": {"test": "", "lint": "eslint ."}}))
    found = config.load(git_repo.path).commands
    assert found["lint"] == "npm run lint" and found["test"] == ""


def test_a_config_file_is_read_as_utf8_whatever_the_locale(git_repo, monkeypatch):
    (git_repo.path / ".cmem-push.json").write_bytes(
        json.dumps({"review": {"reviewers": {"devin": "schnell und gründlich"}}}, ensure_ascii=False).encode("utf-8"))
    import pathlib
    real = pathlib.Path.read_text
    monkeypatch.setattr(pathlib.Path, "read_text",
                        lambda self, encoding=None, errors=None: real(self, encoding=encoding or "ascii", errors=errors))
    assert config.load(git_repo.path)["review"]["reviewers"]["devin"] == "schnell und gründlich"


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


def test_git_failing_to_check_a_branch_name_is_blocked_not_a_bad_name(git_repo, monkeypatch):
    real = config.gitio.run

    def run(repo, *args, **kwargs):
        if args[:1] == ("check-ref-format",):
            return config.gitio.proc.Result(127, "", "git: not found", missing=True)
        return real(repo, *args, **kwargs)
    monkeypatch.setattr(config.gitio, "run", run)
    with pytest.raises(CmemError) as caught:
        config.load(git_repo.path)
    assert caught.value.exit_code == 3 and "branch name" in str(caught.value)


def test_the_config_file_cannot_set_repo(git_repo):
    """cfg.repo is the repo root the tool found. A "repo" key would give cfg["repo"] another answer."""
    (git_repo.path / ".cmem-push.json").write_text(json.dumps({"repo": "/somewhere/else"}))
    with pytest.raises(config.ConfigError) as caught:
        config.load(git_repo.path)
    assert '"repo"' in str(caught.value)


def test_a_command_of_only_spaces_is_not_a_command(git_repo):
    """It would switch the test gate off without anyone having written "no tests"."""
    (git_repo.path / "Makefile").write_text("test:\n\tpytest\n")
    (git_repo.path / ".cmem-push.json").write_text(json.dumps({"commands": {"test": "   "}}))
    assert config.load(git_repo.path).commands["test"] == "make test"


@pytest.mark.parametrize("value", [5, None, ["pytest"], {"run": "pytest"}, True])
def test_a_command_the_tool_does_not_know_must_still_be_text(git_repo, value):
    (git_repo.path / ".cmem-push.json").write_text(json.dumps({"commands": {"typecheck": value}}))
    with pytest.raises(config.ConfigError) as caught:
        config.load(git_repo.path)
    assert "commands.typecheck" in str(caught.value)
