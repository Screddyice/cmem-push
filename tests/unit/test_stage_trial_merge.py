"""trial.check on a throwaway repo: the cases the end-to-end tests do not reach."""
import pytest

from cmem_push import config, gitio, trial

SLUG = "acme/widget"


def pr(repo, files, number=7):
    repo.git("checkout", "-q", "-b", f"feat/{number}", "origin/staging")
    for name, content in files.items():
        (repo.path / name).write_text(content)
    repo.git("add", ".")
    repo.git("commit", "-q", "-m", f"change {number}")
    sha = repo.git("rev-parse", "HEAD")
    repo.git("push", "-q", "origin", f"HEAD:refs/pull/{number}/head")
    repo.git("checkout", "-q", "main")
    return {"number": number, "sha": sha}


def move_base(repo, files):
    repo.git("checkout", "-q", "-B", "moved", "origin/staging")
    for name, content in files.items():
        (repo.path / name).write_text(content)
    repo.git("add", ".")
    repo.git("commit", "-q", "-m", "the base moved")
    repo.git("push", "-q", "origin", "moved:staging")
    repo.git("checkout", "-q", "main")


def cfg(repo, **commands):
    loaded = config.load(repo.path)
    loaded["commands"].update(commands)
    return loaded


def test_failing_names_come_from_the_first_group_once_each_or_the_whole_match():
    out = "FAILED tests/a.py::one - boom\nok\nFAILED tests/b.py::two\nFAILED tests/a.py::one - again\n"
    assert trial.failing(out, r"^FAILED (\S+)") == ["tests/a.py::one", "tests/b.py::two"]
    assert trial.failing(out, r"tests/b\.py::\w+") == ["tests/b.py::two"]


def test_with_no_command_set_nothing_is_fetched_or_tried(git_repo):
    git_repo.git("remote", "set-url", "origin", "/nonexistent")
    assert trial.check(git_repo.path, SLUG, cfg(git_repo), {"number": 7, "sha": "a" * 40}, "staging") == []


def test_a_conflict_github_has_not_noticed_yet_is_caught_here(git_repo):
    facts = pr(git_repo, {"README.md": "theirs\n"})
    move_base(git_repo, {"README.md": "ours\n"})
    assert trial.check(git_repo.path, SLUG, cfg(git_repo, test="true"), facts, "staging") == [
        "conflicts with staging: left for resolve"]


def test_a_command_that_hangs_did_not_run_and_the_work_tree_is_cleaned_up(git_repo, monkeypatch):
    monkeypatch.setattr(trial, "TIMEOUT", 1)
    facts = pr(git_repo, {"new.txt": "new\n"})
    move_base(git_repo, {"other.txt": "other\n"})
    assert trial.check(git_repo.path, SLUG, cfg(git_repo, test="sleep 30"), facts, "staging") == [
        "could not be checked on a trial merge: the test command timed out after 1s"]
    assert git_repo.git("worktree", "list").count("\n") == 0, "only the repo's own work tree is left"


def test_a_work_tree_that_cannot_be_made_leaves_no_folder_behind(git_repo, tmp_path, monkeypatch):
    monkeypatch.setattr(trial.tempfile, "tempdir", str(tmp_path / "scratch"))
    (tmp_path / "scratch").mkdir()
    with pytest.raises(gitio.GitError), trial.worktree(git_repo.path, "no-such-commit"):
        pass
    assert list((tmp_path / "scratch").iterdir()) == []


def test_a_red_base_that_names_no_test_cannot_be_told_from_the_change(git_repo):
    facts = pr(git_repo, {"new.txt": "new\n"})
    move_base(git_repo, {"other.txt": "other\n"})
    loaded = cfg(git_repo, test="echo broken; exit 1", baseline=True, failures=r"^FAILED (\S+)")
    tip = git_repo.git("ls-remote", "origin", "refs/heads/staging").split()[0]
    assert trial.check(git_repo.path, SLUG, loaded, facts, "staging") == [
        f"could not be checked on a trial merge: the tests that already fail on staging ({tip[:8]}) could not be told"]


def test_a_test_command_that_stops_at_its_first_failure_is_never_cleared_by_the_base(git_repo):
    facts = pr(git_repo, {"new.txt": "new\n"})
    move_base(git_repo, {"other.txt": "other\n"})
    # The run stops at test_old, which also fails on the base: a failure after it would never be seen.
    loaded = cfg(git_repo, test="sh -c 'echo FAILED tests/test_app.py::test_old; exit 1' pytest --maxfail=1",
                 baseline=True, failures=r"^FAILED (\S+)")
    said = trial.check(git_repo.path, SLUG, loaded, facts, "staging")
    assert len(said) == 1 and said[0].startswith("test fails on a trial merge with staging")
    assert "the baseline cannot clear it: --maxfail=1 stops the run at the first failure" in said[0]
