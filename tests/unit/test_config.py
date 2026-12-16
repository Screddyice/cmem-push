import json
from pathlib import Path

import pytest

from cmem_push import CmemError, config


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


def test_branch_names_with_slashes_dots_and_dashes_are_accepted(git_repo):
    (git_repo.path / ".cmem-push.json").write_text(json.dumps({"base": "release/1.2-next", "production": "main"}))
    assert config.load(git_repo.path)["base"] == "release/1.2-next"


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


def test_a_config_file_is_read_as_utf8_whatever_the_locale(git_repo, monkeypatch):
    (git_repo.path / ".cmem-push.json").write_bytes(
        json.dumps({"review": {"reviewers": {"devin": "schnell und gründlich"}}}, ensure_ascii=False).encode("utf-8"))
    import pathlib
    real = pathlib.Path.read_text
    monkeypatch.setattr(pathlib.Path, "read_text",
                        lambda self, encoding=None, errors=None: real(self, encoding=encoding or "ascii", errors=errors))
    assert config.load(git_repo.path)["review"]["reviewers"]["devin"] == "schnell und gründlich"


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


@pytest.mark.parametrize("failed", [config.gitio.proc.Result(127, "", "git: not found", missing=True),
                                    config.gitio.proc.Result(128, "", "fatal: git could not run")])
def test_git_failing_to_check_the_tag_name_is_blocked_not_a_bad_tag(git_repo, monkeypatch, failed):
    (git_repo.path / ".cmem-push.json").write_text(json.dumps({"promote": {"tag": "prod-%Y%m%d"}}))
    real = config.gitio.run

    def run(repo, *args, **kwargs):  # only the tag question fails; the branch names still get git's real answer
        return failed if str(args[-1]).startswith("refs/tags/") else real(repo, *args, **kwargs)
    monkeypatch.setattr(config.gitio, "run", run)
    with pytest.raises(CmemError) as caught:
        config.load(git_repo.path)
    assert caught.value.exit_code == 3 and "tag name 'prod-20260102'" in str(caught.value)


def test_the_config_file_cannot_set_repo(git_repo):
    """cfg.repo is the repo root the tool found. A "repo" key would give cfg["repo"] another answer."""
    (git_repo.path / ".cmem-push.json").write_text(json.dumps({"repo": "/somewhere/else"}))
    with pytest.raises(config.ConfigError) as caught:
        config.load(git_repo.path)
    assert '"repo"' in str(caught.value)


@pytest.mark.parametrize("value", [5, None, ["pytest"], {"run": "pytest"}, True])
def test_a_command_the_tool_does_not_know_must_still_be_text(git_repo, value):
    (git_repo.path / ".cmem-push.json").write_text(json.dumps({"commands": {"typecheck": value}}))
    with pytest.raises(config.ConfigError) as caught:
        config.load(git_repo.path)
    assert "commands.typecheck" in str(caught.value)


def test_a_name_the_pattern_allows_but_git_refuses_is_not_a_branch(git_repo):
    """release.lock has only allowed characters; git check-ref-format still refuses it."""
    (git_repo.path / ".cmem-push.json").write_text(json.dumps({"base": "release.lock"}))
    with pytest.raises(config.ConfigError) as caught:
        config.load(git_repo.path)
    assert '"base" must be a branch name' in str(caught.value)


def test_a_build_file_that_is_not_utf8_is_a_config_error_not_a_guess(git_repo):
    (git_repo.path / "Makefile").write_bytes(b"test:\n\tpytest \xff\xfe\n")
    with pytest.raises(config.ConfigError) as caught:
        config.load(git_repo.path)
    assert "Makefile" in str(caught.value) and "UTF-8" in str(caught.value)


@pytest.mark.parametrize("data, named", [({"commands": {"items": "npm run items"}}, "commands.items"),
                                         ({"keys": 1}, '"keys"'),
                                         ({"review": {"get": "high"}}, "review.get"),
                                         ({"review": {"reviewers": {"keys": "security"}}}, "review.reviewers.keys"),
                                         ({"deploy": {"smoke": {"update": "x"}}}, "deploy.smoke.update")])
def test_a_key_that_would_read_back_as_a_dictionary_method_is_refused(git_repo, data, named):
    """cfg.commands.items would hand back the dictionary's own items method, not the command."""
    (git_repo.path / ".cmem-push.json").write_text(json.dumps(data))
    with pytest.raises(config.ConfigError) as caught:
        config.load(git_repo.path)
    assert named in str(caught.value)


@pytest.mark.parametrize("name", [".cmem-push.json", "Makefile"])
def test_a_link_that_points_nowhere_is_a_config_error_not_an_absent_file(git_repo, name):
    (git_repo.path / name).symlink_to(git_repo.path / "gone")
    with pytest.raises(config.ConfigError) as caught:
        config.load(git_repo.path)
    assert name in str(caught.value)


def test_a_method_name_inside_a_list_of_objects_is_refused_too(git_repo):
    (git_repo.path / ".cmem-push.json").write_text('{"deploy": {"targets": [{"name": "a"}, [{"items": "prod"}]]}}')
    with pytest.raises(config.ConfigError, match=r"deploy\.targets\[1\]\[0\]\.items"):
        config.load(git_repo.path)


@pytest.mark.parametrize("name", ["AHEAD", "OVERHEAD", "release-HEAD"])
def test_a_branch_that_only_ends_in_head_is_a_branch(git_repo, name):
    (git_repo.path / ".cmem-push.json").write_text(json.dumps({"base": name}))
    assert config.load(git_repo.path).base == name
