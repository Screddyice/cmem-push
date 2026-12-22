"""trial.check on a throwaway repo: the cases the end-to-end tests do not reach."""
import time

import pytest

from cmem_push import config, gitio, trial

SLUG = "acme/widget"

# A splitter like tests/ci_parts.py: part K of N is one file, named on stdout.
SPLIT = """\
import sys
k, n = int(sys.argv[1]), int(sys.argv[2])
print(f"part{k}.txt")
"""

# The whole suite when no files are named; otherwise only those files. Each file is one "test".
SUITE = """\
import os, sys, time
from pathlib import Path
log = Path(os.environ["TRIAL_LOG"])
files = sys.argv[1:] or [f"part{k}.txt" for k in range(1, 5)]
failed = 0
for name in files:
    start = time.time()
    time.sleep(float(os.environ.get("TRIAL_SLEEP", "0")))
    end = time.time()
    with log.open("a") as out:
        out.write(f"{name} {start:.3f} {end:.3f} {os.getpid()}\\n")
    body = Path(name).read_text() if Path(name).exists() else ""
    if "FAIL" in body or (Path("break-" + name).exists()):
        print(f"FAILED {name}")
        failed = 1
    if os.environ.get("TRIAL_HANG") == name:
        time.sleep(30)
sys.exit(failed)
"""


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


def put_on_staging(repo, files):
    repo.git("checkout", "-q", "-B", "seed", "origin/staging")
    for name, content in files.items():
        path = repo.path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    repo.git("add", ".")
    repo.git("commit", "-q", "-m", "seed the suite")
    repo.git("push", "-q", "origin", "seed:staging")
    repo.git("checkout", "-q", "main")
    repo.git("fetch", "-q", "origin")


def parts_cfg(repo, log, **more):
    loaded = cfg(repo, test=f"TRIAL_LOG={log} python3 suite.py",
                 test_split="python3 split.py {part} {parts}", **more)
    loaded["stage"]["test_parts"] = 4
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


def test_the_trial_suite_runs_in_parts_at_the_same_time(git_repo, tmp_path, monkeypatch):
    """Four parts that each sleep must overlap: one after the other would take about four sleeps."""
    log = tmp_path / "runs"
    put_on_staging(git_repo, {"split.py": SPLIT, "suite.py": SUITE,
                              **{f"part{k}.txt": "ok\n" for k in range(1, 5)}})
    facts = pr(git_repo, {"new.txt": "new\n"})
    move_base(git_repo, {"other.txt": "other\n"})
    monkeypatch.setenv("TRIAL_SLEEP", "0.6")
    started = time.monotonic()
    assert trial.check(git_repo.path, SLUG, parts_cfg(git_repo, log), facts, "staging") == []
    took = time.monotonic() - started
    rows = [line.split() for line in log.read_text().splitlines()]
    assert sorted(row[0] for row in rows) == [f"part{k}.txt" for k in range(1, 5)]
    assert len({row[3] for row in rows}) == 4, "each part must be its own process"
    spans = [(float(row[1]), float(row[2])) for row in rows]
    latest_start, earliest_end = max(s for s, _ in spans), min(e for _, e in spans)
    assert latest_start < earliest_end, "the four parts did not overlap"
    assert took < 2.0, f"the parts ran one after the other ({took:.1f}s)"


def test_failed_lines_from_every_part_are_compared_with_the_base(git_repo, tmp_path):
    """A failure already on the base in one part does not hide a new failure in another."""
    log = tmp_path / "runs"
    put_on_staging(git_repo, {"split.py": SPLIT, "suite.py": SUITE, "part1.txt": "FAIL\n",
                              "part2.txt": "ok\n", "part3.txt": "ok\n", "part4.txt": "ok\n"})
    facts = pr(git_repo, {"break-part3.txt": "break\n"})
    move_base(git_repo, {"other.txt": "other\n"})
    loaded = parts_cfg(git_repo, log, baseline=True, failures=r"^FAILED (\S+)")
    said = trial.check(git_repo.path, SLUG, loaded, facts, "staging")
    assert len(said) == 1 and said[0].startswith("test fails on a trial merge with staging")
    assert "part3.txt" in said[0] and "part1.txt" not in said[0]
    pids = {line.split()[3] for line in log.read_text().splitlines()}
    assert len(pids) >= 4, "the baseline and the trial must each run the four parts"


def test_a_part_that_hangs_is_never_a_pass(git_repo, tmp_path, monkeypatch):
    log = tmp_path / "runs"
    put_on_staging(git_repo, {"split.py": SPLIT, "suite.py": SUITE,
                              **{f"part{k}.txt": "ok\n" for k in range(1, 5)}})
    facts = pr(git_repo, {"new.txt": "new\n"})
    move_base(git_repo, {"other.txt": "other\n"})
    monkeypatch.setattr(trial, "TIMEOUT", 1)
    monkeypatch.setenv("TRIAL_HANG", "part2.txt")
    said = trial.check(git_repo.path, SLUG, parts_cfg(git_repo, log), facts, "staging")
    assert said == ["could not be checked on a trial merge: the test command timed out after 1s"]
    rows = [line.split() for line in log.read_text().splitlines()]
    assert {row[0] for row in rows} >= {"part1.txt", "part3.txt", "part4.txt"}, "the parts that did not hang still ran"
    assert git_repo.git("worktree", "list").count("\n") == 0, "only the repo's own work tree is left"


def test_without_parts_the_trial_still_runs_the_test_command_once(git_repo, tmp_path):
    log = tmp_path / "runs"
    put_on_staging(git_repo, {"suite.py": SUITE, **{f"part{k}.txt": "ok\n" for k in range(1, 5)}})
    facts = pr(git_repo, {"new.txt": "new\n"})
    move_base(git_repo, {"other.txt": "other\n"})
    loaded = cfg(git_repo, test=f"TRIAL_LOG={log} python3 suite.py")
    assert trial.check(git_repo.path, SLUG, loaded, facts, "staging") == []
    rows = [line.split() for line in log.read_text().splitlines()]
    assert len(rows) == 4 and len({row[3] for row in rows}) == 1, "one run of the whole suite, which walks every part"
