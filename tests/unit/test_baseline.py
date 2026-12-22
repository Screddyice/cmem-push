import json
from types import SimpleNamespace

import pytest

from cmem_push import baseline, config, proof, records

PATTERN = r"^FAILED (\S+)"
TEST = "cat failing.txt; test ! -s failing.txt"  # prints the failures the commit lists, and fails if there are any


@pytest.fixture
def args():
    return SimpleNamespace(detail={})


@pytest.fixture
def repo(git_repo):
    """repo(failing, **commands) commits failing.txt and the settings, and returns (cfg, sha)."""
    def make(failing="", **commands):
        commands = {"test": TEST, "baseline": True, "failures": PATTERN, "lint": "", "e2e": "", **commands}
        (git_repo.path / config.FILE).write_text(json.dumps({"commands": commands}))
        sha = git_repo.commit("failing.txt", failing, "tests as they are here")
        return config.load(git_repo.path), sha
    return make


def steps_of(args):
    return [(step["name"], step["outcome"]) for step in args.detail.get("steps", [])]


def test_failures_are_the_names_the_pattern_finds_once_each_in_order():
    output = "FAILED tests/test_b.py::test_two - boom\nok\nFAILED tests/test_a.py::test_one\nFAILED tests/test_b.py::test_two\n"
    assert baseline.failures(output, PATTERN) == ["tests/test_b.py::test_two", "tests/test_a.py::test_one"]
    assert baseline.failures(output, r"^FAILED \S+b\.py\S+") == ["FAILED tests/test_b.py::test_two"], "no group: the match"
    assert baseline.failures("all green\n", PATTERN) == []


def test_a_name_is_kept_the_way_the_ledger_keeps_it():
    assert baseline.failures("FAILED test_mail[someone@example.com]\n", PATTERN) == ["test_mail[[email removed]]"]


def test_printed_names_are_as_the_runner_wrote_them_once_each_in_order():
    output = "FAILED tests/test_b.py::test_two - boom\nok\nFAILED tests/test_a.py::test_one\nFAILED tests/test_b.py::test_two\n"
    assert baseline.printed(output, PATTERN) == ["tests/test_b.py::test_two", "tests/test_a.py::test_one"]
    assert baseline.printed(output, r"^FAILED \S+b\.py\S+") == ["FAILED tests/test_b.py::test_two"], "no group: the match"
    assert baseline.printed("FAILED test_mail[someone@example.com]\n", PATTERN) == ["test_mail[someone@example.com]"]
    assert baseline.printed("FAILED x\n", r"FAILED ()(\S+)") == [], "the first group, even when it is empty"
    assert baseline.printed("anything\n", "") == []


def test_trial_resolve_and_the_proof_read_failing_names_through_the_baseline_parser():
    from types import SimpleNamespace

    from cmem_push import resolve_loop, trial
    from cmem_push.proving import Prover

    output = "FAILED tests/a.py::one - boom\nok\nFAILED tests/b.py::two\nFAILED tests/a.py::one - again\n"
    assert trial.failing(output, PATTERN) == baseline.failures(output, PATTERN)
    assert resolve_loop._failing({"commands": {"failures": PATTERN}}, output) == sorted(baseline.printed(output, PATTERN))
    prover = Prover.__new__(Prover)
    prover.cfg = SimpleNamespace(commands=SimpleNamespace(failures=PATTERN))
    assert prover._names(SimpleNamespace(out=output, err="", timed_out=False)) == set(baseline.printed(output, PATTERN))
    assert resolve_loop._failing({"commands": {"failures": ""}}, output) == []
    assert prover._names(SimpleNamespace(out=output, err="", timed_out=True)) == set()


def test_the_base_is_run_once_per_sha_in_a_clean_tree_and_then_read_from_the_ledger(args, repo, git_repo, sandbox):
    count = sandbox / "runs"
    cfg, sha = repo("FAILED test_old\nFAILED test_older\n", test=f"echo run >> {count}; {TEST}")
    (git_repo.path / "failing.txt").write_text("")  # an edit that was never committed must not hide them
    assert baseline.on_base(args, cfg, git_repo.slug, git_repo.path, sha) == ["test_old", "test_older"]
    assert baseline.on_base(args, cfg, git_repo.slug, git_repo.path, sha) == ["test_old", "test_older"]
    assert count.read_text() == "run\n", "the second answer came from the ledger"
    stored = records.get_baseline(git_repo.slug, sha, cfg.commands.test)
    assert stored["failures"] == ["test_old", "test_older"] and stored["seconds"] >= 0
    assert steps_of(args) == [("baseline", "ok")], "a red base is a fact, not a failed step of this change"
    assert args.detail["steps"][0]["why"] == "2 tests fail on the base"


def test_a_green_base_is_stored_as_no_failures(args, repo, git_repo):
    cfg, sha = repo("")
    assert baseline.on_base(args, cfg, git_repo.slug, git_repo.path, sha) == []
    assert records.get_baseline(git_repo.slug, sha, cfg.commands.test)["failures"] == []


def test_setup_runs_before_the_base_tests(args, repo, git_repo):
    cfg, sha = repo("", setup="echo FAILED test_from_setup > failing.txt")
    assert baseline.on_base(args, cfg, git_repo.slug, git_repo.path, sha) == ["test_from_setup"]
    assert steps_of(args) == [("baseline:setup", "ok"), ("baseline", "ok")]


@pytest.mark.parametrize("commands, said", [
    ({"test": "echo broke; exit 2"}, "matched no test name"),
    ({"test": "no-such-runner"}, "could not start"),
    ({"setup": "exit 1"}, "setup"),
])
def test_a_baseline_that_cannot_be_taken_is_blocked_and_nothing_is_stored(args, repo, git_repo, commands, said):
    cfg, sha = repo("FAILED test_old\n", **commands)
    with pytest.raises(Exception) as stopped:
        baseline.on_base(args, cfg, git_repo.slug, git_repo.path, sha)
    assert stopped.value.exit_code == 3 and said in str(stopped.value)
    assert records.get_baseline(git_repo.slug, sha, cfg.commands.test) is None


def judged(args, tmp_path, output, known, again=()):
    asked = []

    def rerun(name):
        asked.append(name)
        return name in again

    judge = baseline.Judge(PATTERN, lambda: known, rerun)
    ran = proof.run(args, "test", f"printf '{output}'; exit 1", tmp_path, judge=judge)
    return ran, judge, asked


def test_failures_that_are_all_on_the_base_do_not_fail_the_change(args, tmp_path):
    ran, judge, asked = judged(args, tmp_path, r"FAILED test_old\n", ["test_old", "test_other"])
    assert (ran.outcome, ran.why) == ("ok", "1 failure is also on the base")
    assert judge.known == ["test_old"] and judge.new == [] and asked == []
    assert steps_of(args) == [("test", "ok")]


def test_a_new_failure_counts_once_it_fails_again_on_its_own(args, tmp_path):
    ran, judge, asked = judged(args, tmp_path, r"FAILED test_old\nFAILED test_new\n", ["test_old"], again=["test_new"])
    assert ran.outcome == "failed" and ran.why == "1 new failure: test_new"
    assert asked == ["test_new"] and judge.new == ["test_new"] and judge.known == ["test_old"]
    assert judge.to_dict() == {"new": ["test_new"], "known": ["test_old"], "passed_again": [], "failfast": ""}


def test_a_new_failure_that_passes_when_run_again_does_not_count_and_is_reported(args, tmp_path):
    ran, judge, _ = judged(args, tmp_path, r"FAILED test_flaky\n", [])
    assert ran.outcome == "ok" and judge.passed_again == ["test_flaky"]
    assert "test_flaky passed when run again" in ran.why


def test_a_failed_run_with_no_name_in_it_stays_failed_and_the_base_is_not_asked(args, tmp_path):
    def base():
        raise AssertionError("nothing to compare, so the base is never run")

    ran = proof.run(args, "test", "echo segfault; exit 139", tmp_path, judge=baseline.Judge(PATTERN, base, None))
    assert ran.outcome == "failed" and "matched no test name" in ran.why and "exit 139" in ran.why


def test_rerun_runs_the_one_test_through_the_rerun_command(args, repo, git_repo, tmp_path):
    cfg, _ = repo("", rerun="echo {test} >> asked; test {test} != 'tests/a b.py::still_red'")
    rerun = baseline.rerunner(args, cfg, tmp_path)
    assert rerun("tests/a b.py::still_red") is True and rerun("tests/a.py::now_green") is False
    assert (tmp_path / "asked").read_text() == "tests/a b.py::still_red\ntests/a.py::now_green\n", "quoted as one word"
    assert steps_of(args) == [("rerun", "failed"), ("rerun", "ok")]


def test_without_a_rerun_command_the_whole_suite_runs_again_once(args, repo, git_repo, tmp_path):
    cfg, _ = repo("", test="echo run >> runs; echo FAILED test_still_red; exit 1")
    rerun = baseline.rerunner(args, cfg, tmp_path)
    assert rerun("test_still_red") is True and rerun("test_was_flaky") is False
    assert (tmp_path / "runs").read_text() == "run\n"


def test_a_rerun_command_without_the_test_placeholder_is_a_config_error(args, repo, tmp_path):
    cfg, _ = repo("", rerun="pytest -q")
    with pytest.raises(Exception) as stopped:
        baseline.rerunner(args, cfg, tmp_path)
    assert stopped.value.exit_code == 2 and "commands.rerun" in str(stopped.value)


def test_a_rerun_that_cannot_run_is_blocked(args, repo, tmp_path):
    cfg, _ = repo("", rerun="no-such-runner {test}")
    with pytest.raises(Exception) as stopped:
        baseline.rerunner(args, cfg, tmp_path)("test_new")
    assert stopped.value.exit_code == 3


def test_a_whole_suite_rerun_that_fails_without_naming_a_test_clears_nothing(args, repo, tmp_path):
    cfg, _ = repo("", test="echo crashed; exit 3")
    assert baseline.rerunner(args, cfg, tmp_path)("test_new") is True, "it did not pass, so it still counts"


def test_a_whole_suite_rerun_that_passes_clears_every_name_with_one_run(args, repo, tmp_path):
    cfg, _ = repo("", test="echo run >> runs")
    rerun = baseline.rerunner(args, cfg, tmp_path)
    assert rerun("test_a") is False and rerun("test_b") is False
    assert (tmp_path / "runs").read_text() == "run\n"


def test_a_new_failure_is_run_again_under_the_name_the_runner_printed(args, tmp_path):
    asked = []
    judge = baseline.Judge(PATTERN, lambda: [], lambda name: asked.append(name) or True)
    ran = proof.run(args, "test", "echo 'FAILED test_mail[someone@example.com]'; exit 1", tmp_path, judge=judge)
    assert asked == ["test_mail[someone@example.com]"], "the scrubbed name would not find the test"
    assert judge.new == ["test_mail[[email removed]]"] and "[email removed]" in ran.why, "what is kept and shown is scrubbed"


def test_the_whole_suite_rerun_matches_names_the_way_the_ledger_keeps_them(args, repo, tmp_path):
    cfg, _ = repo("", test="echo 'FAILED test_mail[someone@example.com]'; exit 1")
    rerun = baseline.rerunner(args, cfg, tmp_path)
    assert rerun("test_mail[someone@example.com]") is True and rerun("test_other") is False


def test_two_failures_the_ledger_would_keep_under_one_name_are_both_run_again(args, tmp_path):
    asked = []
    judge = baseline.Judge(PATTERN, lambda: [], lambda name: asked.append(name) or "two@" in name)
    ran = proof.run(args, "test", "echo 'FAILED test_mail[one@example.com]'; echo 'FAILED test_mail[two@example.com]'; exit 1",
                    tmp_path, judge=judge)
    assert asked == ["test_mail[one@example.com]", "test_mail[two@example.com]"]
    assert ran.outcome == "failed" and len(judge.new) == 1, "the first one passing again does not clear the second"


@pytest.mark.parametrize("flag", ["-x", "--exitfirst", "--maxfail=2", "--maxfail 2", "--bail", "--bail=1",
                                  "--fail-fast", "-failfast"])
def test_a_fail_fast_run_is_never_cleared_by_the_base(args, tmp_path, flag):
    def base():
        raise AssertionError("a run that stopped at the first failure is never compared with the base")

    judge = baseline.Judge(PATTERN, base, None)
    ran = proof.run(args, "test", f"printf 'FAILED test_old\\n'; exit 1 # runner {flag} tests", tmp_path, judge=judge)
    assert ran.outcome == "failed"
    assert flag.split("=")[0].split()[0] in ran.why and "the whole suite" in ran.why
    assert judge.to_dict()["failfast"] == flag.split()[0]


@pytest.mark.parametrize("command", ["pytest -xvs tests", "python -m pytest -vx", "pytest tests -sx",
                                     "py.test -qx", "pytest -xk smoke"])
def test_x_among_pytests_short_flags_is_fail_fast(args, tmp_path, command):
    """pytest -xvs stops at the first failure like pytest -x: a failure on the base must not clear it."""
    judge = baseline.Judge(PATTERN, lambda: ["test_old"], None)
    ran = proof.run(args, "test", f"printf 'FAILED test_old\\n'; exit 1 # {command}", tmp_path, judge=judge)
    assert ran.outcome == "failed" and judge.to_dict()["failfast"], ran.why


@pytest.mark.parametrize("command", ["pytest -rx tests", "pytest -rxXs", "set -e; pytest -v tests", "tar -xzf a.tgz"])
def test_x_as_a_value_or_outside_pytest_is_not_fail_fast(command):
    assert baseline.failfast(command) == ""


@pytest.mark.parametrize("command", ["pytest -xvs-free", "pytest --exitfirst-later", "run-x tests",
                                     "pytest tests/test-x.py", "npm run bail"])
def test_a_flag_inside_another_word_is_not_fail_fast(command):
    assert baseline.failfast(command) == ""
