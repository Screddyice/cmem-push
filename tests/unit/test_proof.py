import json
from types import SimpleNamespace

import pytest

from cmem_push import config, proof


@pytest.fixture
def args():
    return SimpleNamespace(detail={})


def settings(git_repo, **commands):
    (git_repo.path / config.FILE).write_text(json.dumps({"commands": commands}))
    return config.load(git_repo.path)


def outcomes(args):
    return [(step["name"], step["outcome"]) for step in args.detail.get("steps", [])]


def test_the_work_tree_holds_the_commit_and_nothing_else_and_is_removed_afterwards(git_repo):
    sha = git_repo.commit("src/app.py", "x = 1\n")
    (git_repo.path / "local-only.txt").write_text("never committed\n")
    (git_repo.path / "src/app.py").write_text("x = 2  # edited, not committed\n")
    with proof.worktree(git_repo.path, sha) as tree:
        assert tree != git_repo.path and tree.is_relative_to(config.home())
        assert (tree / "src/app.py").read_text() == "x = 1\n", "the commit, not the edited file"
        assert not (tree / "local-only.txt").exists(), "an untracked file cannot make a test pass"
        assert git_repo.git("rev-parse", "HEAD", cwd=tree) == sha
    assert not tree.exists()
    assert git_repo.git("worktree", "list").count("\n") == 0, "git forgot the work tree as well"


def test_the_work_tree_is_removed_when_the_work_inside_it_fails(git_repo):
    with pytest.raises(RuntimeError):
        with proof.worktree(git_repo.path, git_repo.git("rev-parse", "HEAD")) as tree:
            raise RuntimeError("the tests crashed")
    assert not tree.exists()


def test_a_commit_that_does_not_exist_is_blocked(git_repo):
    with pytest.raises(Exception) as stopped:
        with proof.worktree(git_repo.path, "0" * 40):
            pass
    assert stopped.value.exit_code == 3
    assert list((config.home() / "worktrees").iterdir()) == [], "nothing is left behind"


def test_a_command_that_passes_is_ok_with_its_real_output(args, tmp_path):
    ran = proof.run(args, "lint", "echo checked; echo careful >&2", tmp_path)
    assert (ran.outcome, ran.code, ran.name, ran.command) == ("ok", 0, "lint", "echo checked; echo careful >&2")
    assert "checked" in ran.output and "careful" in ran.output and ran.seconds >= 0
    assert outcomes(args) == [("lint", "ok")]


def test_a_command_runs_in_the_folder_it_is_given(args, tmp_path):
    assert proof.run(args, "test", "pwd", tmp_path).output.strip() == str(tmp_path.resolve())


def test_a_command_that_exits_non_zero_is_failed(args, tmp_path):
    ran = proof.run(args, "test", "echo 1 failed; exit 4", tmp_path)
    assert (ran.outcome, ran.code, ran.why) == ("failed", 4, "exit 4")
    assert args.detail["steps"][0]["outcome"] == "failed" and args.detail["steps"][0]["why"] == "exit 4"


def test_a_command_that_runs_out_of_time_or_cannot_start_is_blocked_not_failed(args, tmp_path):
    slow = proof.run(args, "test", "sleep 5", tmp_path, timeout=0.3)
    assert slow.outcome == "blocked" and "timed out" in slow.why
    gone = proof.run(args, "lint", "no-such-linter-here --check", tmp_path)
    assert gone.outcome == "blocked" and "could not start" in gone.why
    assert outcomes(args) == [("test", "blocked"), ("lint", "blocked")]


def test_the_tail_is_the_end_of_the_output(args, tmp_path):
    ran = proof.run(args, "test", "seq 1 500", tmp_path)
    assert ran.tail(lines=3) == "498\n499\n500"
    assert len(ran.tail(lines=400, chars=50)) <= 50 and ran.tail(lines=400, chars=50).endswith("500")
    assert ran.to_dict()["output"] == ran.tail() and "output" in ran.to_dict()


def test_run_all_runs_what_is_set_in_order_and_records_what_is_not(args, git_repo, tmp_path):
    cfg = settings(git_repo, setup="echo installed > ready", test="cat ready", lint="", e2e="")
    ran = proof.run_all(args, cfg, tmp_path)
    assert [(r.name, r.outcome) for r in ran] == [("setup", "ok"), ("lint", "skipped"), ("typecheck", "skipped"),
                                                  ("test", "ok"), ("e2e", "skipped")]
    assert ran[3].output.strip() == "installed", "setup ran first, in the same folder"
    assert ran[1].why == "no lint command is set" and outcomes(args)[1] == ("lint", "skipped")


def test_without_a_setup_command_there_is_no_setup_step(args, git_repo, tmp_path):
    ran = proof.run_all(args, settings(git_repo, test="true", lint="", e2e=""), tmp_path)
    assert [r.name for r in ran] == ["lint", "typecheck", "test", "e2e"]
    assert "setup" not in dict(outcomes(args))


def test_run_all_stops_at_the_first_command_that_does_not_pass(args, git_repo, tmp_path):
    cfg = settings(git_repo, lint="exit 1", typecheck="touch ran-anyway", test="touch ran-anyway", e2e="")
    ran = proof.run_all(args, cfg, tmp_path)
    assert [(r.name, r.outcome) for r in ran] == [("lint", "failed"), ("typecheck", "skipped"),
                                                  ("test", "skipped"), ("e2e", "skipped")]
    assert ran[2].why == "lint did not pass" and not (tmp_path / "ran-anyway").exists()
    assert proof.passed(ran) is False and proof.passed(ran[1:]) is False


def test_passed_wants_every_command_ok_or_not_set(args, git_repo, tmp_path):
    assert proof.passed(proof.run_all(args, settings(git_repo, test="true", lint="", e2e=""), tmp_path)) is True


def test_a_judge_may_clear_a_failed_command_and_the_step_follows(args, git_repo, tmp_path):
    def also_on_the_base(ran):
        ran.outcome, ran.why = "ok", "1 failure is also on the base"

    cfg = settings(git_repo, test="echo FAILED test_old; exit 1", e2e="echo e2e ran", lint="")
    ran = proof.run_all(args, cfg, tmp_path, judges={"test": also_on_the_base})
    assert [(r.name, r.outcome) for r in ran][2:] == [("test", "ok"), ("e2e", "ok")]
    step = args.detail["steps"][2]
    assert (step["name"], step["outcome"], step["why"]) == ("test", "ok", "1 failure is also on the base")
