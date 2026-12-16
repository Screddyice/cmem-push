import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from cmem_push import config, proof

RUNNER = """status=0
for t in tests/test_*.sh; do
  [ -e "$t" ] || continue
  sh "$t" || { echo "FAILED $t"; status=1; }
done
exit $status
"""
WANTS_TWO = "grep -q 2 value.txt\n"  # fails on the base, where value.txt holds 1
GREEN = {"tests/test_green.sh": "true\n"}  # an older test that passes on the base: it shows that the runner works there


@pytest.fixture
def args():
    return SimpleNamespace(detail={})


@pytest.fixture
def branch(git_repo):
    """branch(files, removed, **commands): a base with value.txt = 1 and a runner, then a branch with
    the files. Returns (cfg, base sha, head sha, changed names)."""
    def make(files, removed=(), seed=None, **commands):
        commands = {"test": "sh run-tests.sh", "lint": "", "e2e": "", **commands}
        (git_repo.path / config.FILE).write_text(json.dumps({"commands": commands}))
        for name, content in {"run-tests.sh": RUNNER, "value.txt": "1\n", **(seed or {})}.items():
            base = git_repo.commit(name, content, "base")
        git_repo.git("checkout", "-q", "-b", "feat")
        for name in removed:
            git_repo.git("rm", "-q", "--", name)
        for name, content in files.items():
            head = git_repo.commit(name, content, "change")
        return config.load(git_repo.path), base, head, [*files, *removed]
    return make


def prove(args, git_repo, made, **more):
    cfg, base, head, names = made
    return proof.red_first(args, cfg, git_repo.path, base, head, names, **more)


@pytest.mark.parametrize("name, kind", [
    ("tests/unit/test_app.py", "tests"), ("src/app.test.ts", "tests"), ("src/app.spec.tsx", "tests"),
    ("pkg/conn_test.go", "tests"), ("src/FooTest.java", "tests"), ("tests/conftest.py", "tests"),
    ("tests/fakes/gh", "tests"), ("src/__tests__/app.js", "tests"), ("e2e/login.ts", "tests"),
    ("src/app.py", "production"), ("src/contest.py", "production"), ("src/latest.ts", "production"),
    (".github/workflows/ci.yml", "production"), ("pyproject.toml", "production"), ("Makefile", "production"),
    ("README.md", "other"), ("docs/guide.rst", "other"), ("LICENSE", "other"), ("logo.png", "other"),
    ("package-lock.json", "other"), ("sub/yarn.lock", "other"), ("dist/app.js", "other"),
    ("requirements.txt", "production"), ("CMakeLists.txt", "production"), ("dist/app.test.js", "other"),
    ("app/user_spec.rb", "tests"), ("src/app-test.js", "tests"), ("src/inspector.py", "production"),
])
def test_every_changed_file_is_a_test_production_code_or_neither(name, kind):
    found = proof.kinds([name], generated=["dist/"])
    assert found[kind] == [name] and sum(map(len, found.values())) == 1


def test_a_test_that_fails_on_the_base_code_and_ships_with_the_fix_is_the_proof(args, git_repo, branch):
    found = prove(args, git_repo, branch({"value.txt": "2\n", "tests/test_value.sh": WANTS_TWO}, seed=GREEN))
    assert found.status == "proved" and found.tests == ["tests/test_value.sh"]
    assert "FAILED tests/test_value.sh" in found.ran.output and found.ran.code == 1
    assert found.to_dict()["command"] == "sh run-tests.sh" and "FAILED" in found.to_dict()["output"]
    step = args.detail["steps"][0]
    assert (step["name"], step["outcome"]) == ("red-first", "ok") and "failed on the base code" in step["why"]


def test_changed_tests_that_pass_on_the_base_code_prove_nothing(args, git_repo, branch):
    found = prove(args, git_repo, branch({"value.txt": "2\n", "tests/test_value.sh": "test -s value.txt\n"}))
    assert found.status == "not_red" and "pass on the base code" in found.why
    assert args.detail["steps"][0]["outcome"] == "failed"


def test_production_code_with_no_test_change_fails_without_running_anything(args, git_repo, branch):
    found = prove(args, git_repo, branch({"value.txt": "2\n"}))
    assert found.status == "no_tests" and "--no-tests-reason" in found.why and found.ran is None
    assert args.detail == {}


def test_a_reason_waives_the_proof_and_is_kept(args, git_repo, branch):
    found = prove(args, git_repo, branch({"value.txt": "2\n"}), reason="a workflow file; nothing here can run it")
    assert found.status == "waived" and found.why == "a workflow file; nothing here can run it"
    assert found.ok and args.detail == {}


@pytest.mark.parametrize("files, why", [
    ({"README.md": "# widget\n\nMore.\n"}, "no production code changed"),
    ({"tests/test_more.sh": "true\n"}, "only tests changed"),
])
def test_a_change_without_production_code_needs_no_proof(args, git_repo, branch, files, why):
    found = prove(args, git_repo, branch(files))
    assert (found.status, found.why, found.ok) == ("not_needed", why, True)


def test_without_a_test_command_the_proof_is_blocked(args, git_repo, branch):
    found = prove(args, git_repo, branch({"value.txt": "2\n", "tests/test_value.sh": WANTS_TWO}, test=""))
    assert found.status == "blocked" and "no test command" in found.why and not found.ok


def test_a_proof_command_runs_only_the_changed_tests(args, git_repo, branch):
    one = "sh -c 'for t in \"$@\"; do echo ran \"$t\"; sh \"$t\" || exit 1; done' -- {files}"
    made = branch({"value.txt": "2\n", "tests/my dir/test_value.sh": WANTS_TWO}, seed={"tests/test_slow.sh": "true\n"},
                  proof=one)
    found = prove(args, git_repo, made)
    assert found.status == "proved" and found.ran.output.strip() == "ran tests/my dir/test_value.sh"


def test_a_failure_the_base_already_has_is_not_the_proof(args, git_repo, branch):
    seed = {"tests/test_old.sh": "false\n"}
    passes = branch({"value.txt": "2\n", "tests/test_value.sh": "test -s value.txt\n"}, seed=seed,
                    failures=r"^FAILED (\S+)")
    found = prove(args, git_repo, passes, known=lambda: ["tests/test_old.sh"])
    assert found.status == "not_red" and "already" in found.why


def test_a_new_failure_beside_an_old_one_is_the_proof_and_is_named(args, git_repo, branch):
    made = branch({"value.txt": "2\n", "tests/test_value.sh": WANTS_TWO}, seed={"tests/test_old.sh": "false\n"},
                  failures=r"^FAILED (\S+)")
    found = prove(args, git_repo, made, known=lambda: ["tests/test_old.sh"])
    assert found.status == "proved" and found.failures == ["tests/test_value.sh"]


def test_a_test_the_change_deletes_is_not_run_on_the_base_code(args, git_repo, branch):
    made = branch({"value.txt": "2\n", "tests/test_value.sh": "test -s value.txt\n"},
                  removed=["tests/test_gone.sh"], seed={"tests/test_gone.sh": "false\n"})
    assert prove(args, git_repo, made).status == "not_red", "the deleted test failing would be a false proof"


def test_setup_runs_first_and_a_setup_that_fails_blocks_the_proof(args, git_repo, branch):
    files = {"value.txt": "2\n", "tests/test_value.sh": "test -e installed && grep -q 2 value.txt\n"}
    assert prove(args, git_repo, branch(files, seed=GREEN, setup="touch installed")).status == "proved"
    (git_repo.path / config.FILE).write_text(json.dumps({"commands": {"test": "sh run-tests.sh", "setup": "exit 7"}}))
    cfg = config.load(git_repo.path)
    found = proof.red_first(args, cfg, git_repo.path, "HEAD~2", "HEAD", ["value.txt", "tests/test_value.sh"])
    assert found.status == "blocked" and "setup" in found.why


def test_a_proof_run_that_cannot_finish_is_blocked_not_red(args, git_repo, branch, monkeypatch):
    monkeypatch.setattr(proof, "TIMEOUT", 0.3)
    found = prove(args, git_repo, branch({"value.txt": "2\n", "tests/test_value.sh": WANTS_TWO}, test="sleep 5"))
    assert found.status == "blocked" and "timed out" in found.why
    assert args.detail["steps"][0]["outcome"] == "blocked"


def test_a_failure_with_no_name_on_a_base_that_already_fails_is_blocked(args, git_repo, branch):
    made = branch({"value.txt": "2\n", "tests/test_value.sh": WANTS_TWO}, test="echo crashed; exit 2",
                  failures=r"^FAILED (\S+)")
    found = prove(args, git_repo, made, known=lambda: ["tests/test_old.sh"])
    assert found.status == "blocked" and "named no test" in found.why
    assert args.detail["steps"][0]["outcome"] == "blocked"
    found = prove(args, git_repo, made, known=lambda: [])
    assert found.status == "blocked", "a baseline that was green does not show that the runner works in this run"


def test_a_proof_command_without_the_files_placeholder_is_a_config_error(args, git_repo, branch):
    with pytest.raises(Exception) as stopped:  # config.load refuses it, before any test runs
        prove(args, git_repo, branch({"value.txt": "2\n", "tests/test_value.sh": WANTS_TWO}, proof="sh run-tests.sh"))
    assert stopped.value.exit_code == 2 and "commands.proof" in str(stopped.value)


ONE = "sh -c 'echo given \"$@\"; for t in \"$@\"; do sh \"$t\" || exit 1; done' -- {files}"


def test_the_proof_command_is_given_only_test_files_it_can_run(args, git_repo, branch):
    made = branch({"value.txt": "2\n", "tests/test_value.sh": WANTS_TWO, "tests/helpers/data.txt": "fixture\n",
                   "tests/conftest.py": "# shared set-up\n"}, removed=["tests/test_gone.sh"],
                  seed={"tests/test_gone.sh": "true\n", **GREEN}, proof=ONE)
    found = prove(args, git_repo, made)
    assert found.ran.output.strip() == "given tests/test_value.sh", "a deleted test or a fixture would fail for the wrong reason"
    assert found.status == "proved" and "tests/helpers/data.txt" in found.tests


def test_when_no_changed_test_file_can_be_run_alone_the_whole_test_command_runs(args, git_repo, branch):
    made = branch({"value.txt": "2\n", "tests/helpers/data.txt": "fixture\n"}, seed={"tests/test_old.sh": "true\n"}, proof=ONE)
    found = prove(args, git_repo, made)
    assert found.ran.command == "sh run-tests.sh" and found.status == "not_red"


PASSES = "test -s value.txt\n"  # passes on the base too
OLD = {"tests/test_old.sh": WANTS_TWO}  # red on the base and green on the branch; the change does not touch it
EACH = "sh -c 'bad=0; for t in \"$@\"; do sh \"$t\" || { echo \"FAILED $t\"; bad=1; }; done; exit $bad' -- {files}"
NAMED = r"^FAILED (\S+)"


@pytest.mark.parametrize("pattern, status, why", [
    ("", "blocked", "fails without the changed tests too"), (NAMED, "not_red", "already failed before")])
def test_an_untouched_test_that_is_red_on_the_base_does_not_prove_a_changed_one_that_passes_there(
        args, git_repo, branch, pattern, status, why):
    found = prove(args, git_repo, branch({"value.txt": "2\n", "tests/test_value.sh": PASSES}, seed=OLD, failures=pattern))
    assert (found.status, found.ok) == (status, False) and why in found.why, found.why
    if not pattern:
        assert "commands.failures" in found.why and "--no-tests-reason" in found.why, "it says how to go on"
        assert args.detail["steps"][0]["outcome"] == "blocked"


def test_a_changed_test_named_beside_an_old_failure_is_the_proof_without_a_baseline(args, git_repo, branch):
    made = branch({"value.txt": "2\n", "tests/test_value.sh": WANTS_TWO}, seed=OLD, failures=NAMED)
    found = prove(args, git_repo, made)
    assert found.status == "proved" and found.failures == ["tests/test_value.sh"]


def test_a_red_run_is_made_again_without_the_changed_tests(args, git_repo, branch):
    made = branch({"value.txt": "2\n", "tests/test_value.sh": WANTS_TWO}, seed={"tests/test_old.sh": "true\n"})
    assert prove(args, git_repo, made).status == "proved"
    assert [step["name"] for step in args.detail["steps"]] == ["red-first", "red-first:without"]
    assert args.detail["steps"][1]["outcome"] == "ok"


def test_the_first_test_of_a_repo_is_proved_by_name_though_the_runner_fails_when_it_finds_none(args, git_repo, branch):
    made = branch({"value.txt": "2\n", "tests/test_value.sh": WANTS_TWO},
                  test="ls tests/test_*.sh && sh run-tests.sh", failures=NAMED)
    assert prove(args, git_repo, made).status == "proved"
    assert [step["name"] for step in args.detail["steps"]] == ["red-first"]


def test_a_deleted_test_that_was_red_does_not_hide_the_proof(args, git_repo, branch):
    made = branch({"value.txt": "2\n", "tests/test_value.sh": WANTS_TWO}, removed=["tests/test_old.sh"], seed={**OLD, **GREEN})
    assert prove(args, git_repo, made).status == "proved"


def test_a_proof_command_needs_no_second_run_for_a_failure_named_in_a_new_test_file(args, git_repo, branch):
    made = branch({"value.txt": "2\n", "tests/test_value.sh": WANTS_TWO}, seed=OLD, proof=EACH, failures=NAMED)
    assert prove(args, git_repo, made).status == "proved"
    assert [step["name"] for step in args.detail["steps"]] == ["red-first"]


@pytest.mark.parametrize("before, status", [(PASSES, "proved"), ("false\n", "blocked")])
def test_a_changed_file_that_was_red_before_the_change_proves_nothing_on_its_own(args, git_repo, branch, before, status):
    made = branch({"value.txt": "2\n", "tests/test_value.sh": WANTS_TWO}, seed={"tests/test_value.sh": before}, proof=EACH)
    found = prove(args, git_repo, made)
    assert found.status == status, found.why


def test_a_run_without_the_changed_tests_that_cannot_finish_blocks_the_proof(args, git_repo, branch, monkeypatch):
    real = proof.proc.run

    def run(command, **more):  # only the run without the changed test hangs
        hangs = command == "sh run-tests.sh" and not (Path(more["cwd"]) / "tests" / "test_value.sh").exists()
        return proof.proc.Result(124, "", "", timed_out=True) if hangs else real(command, **more)
    monkeypatch.setattr(proof.proc, "run", run)
    found = prove(args, git_repo, branch({"value.txt": "2\n", "tests/test_value.sh": WANTS_TWO}, seed=OLD))
    assert found.status == "blocked" and "timed out" in found.why


GATE = "sh run-tests.sh; echo coverage is under the limit; exit 1"  # red with or without the change, and names no test for it


def test_a_failure_named_in_a_new_test_file_is_the_proof_on_a_base_that_is_red_with_no_name(args, git_repo, branch):
    made = branch({"value.txt": "2\n", "tests/test_value.sh": WANTS_TWO}, seed={"tests/test_old.sh": "true\n"},
                  test=GATE, failures=NAMED)
    found = prove(args, git_repo, made)
    assert (found.status, found.failures) == ("proved", ["tests/test_value.sh"]), found.why
    assert [(step["name"], step["outcome"]) for step in args.detail["steps"]] == [("red-first", "ok")]


def test_an_old_failure_the_run_without_the_changed_tests_did_not_name_proves_nothing(args, git_repo, branch):
    crash = "[ -e tests/test_value.sh ] || { echo crashed; exit 2; }; sh run-tests.sh"
    found = prove(args, git_repo, branch({"value.txt": "2\n", "tests/test_value.sh": PASSES}, seed=OLD, test=crash,
                                         failures=NAMED))
    assert (found.status, found.failures) == ("blocked", []) and "tests/test_old.sh" in found.why, found.why
    assert "--no-tests-reason" in found.why and "Set commands.failures" not in found.why, "it is set already"


@pytest.mark.parametrize("changed, status, failures", [
    (WANTS_TWO, "proved", ["tests/test_value.sh"]), (PASSES, "blocked", [])], ids=["new-test-fails", "new-test-passes"])
def test_beside_a_failure_nothing_explains_only_the_new_test_file_decides(args, git_repo, branch, changed, status, failures):
    crash = "[ -e tests/test_value.sh ] || { echo crashed; exit 2; }; sh run-tests.sh"
    found = prove(args, git_repo, branch({"value.txt": "2\n", "tests/test_value.sh": changed}, seed=OLD, test=crash,
                                         failures=NAMED))
    assert "FAILED tests/test_old.sh" in found.ran.output, "the old failure is there in both cases"
    assert (found.status, found.failures) == (status, failures), "and it is never credited"


@pytest.mark.parametrize("name, status", [
    ("tests/test_value.sh", "proved"), ("./tests/test_value.sh::one", "proved"), ("tests/test_old.sh", "blocked"),
    ("tests/test_old.sh[tests/test_value.sh]", "blocked"), ("tests/test_value.sh.old", "blocked"),
    ("more/tests/test_value.sh", "blocked"), ("TestValue", "blocked")])
def test_only_a_name_that_starts_with_the_new_test_file_is_tied_to_it(args, git_repo, branch, name, status):
    says = f"[ ! -e tests/test_value.sh ] || echo 'FAILED {name}'; exit 1"
    made = branch({"value.txt": "2\n", "tests/test_value.sh": WANTS_TWO}, seed=OLD, test=says, failures=NAMED)
    assert prove(args, git_repo, made).status == status


@pytest.mark.parametrize("was", ["tests/test_value.sh", "tests/test_before.sh"], ids=["edited", "moved"])
def test_a_test_file_the_base_already_had_is_not_new_though_its_failure_has_a_name(args, git_repo, branch, was):
    old = "# an old test that is red on the base\n" * 5 + WANTS_TWO
    crash = f"[ ! -e {was} ] || ! grep -q old {was} || grep -q edited {was} || {{ echo crashed; exit 2; }}; {GATE}"
    made = branch({"value.txt": "2\n", "tests/test_value.sh": old + "# edited\n"}, seed={"tests/test_old.sh": "true\n", was: old},
                  removed=[] if was == "tests/test_value.sh" else [was], test=crash, failures=NAMED)
    found = prove(args, git_repo, made)
    assert "FAILED tests/test_value.sh" in found.ran.output and found.status == "blocked", found.why


# Like most runners: it needs its own dependency, then loads every test, and only then runs them by name.
LOADS = """[ -e runner.txt ] || { echo "runner error: missing dependency"; exit 1; }
stop=; [ "$1" = --bail ] && { stop=1; shift; }
[ $# -gt 0 ] || set -- tests/test_*.sh
for t in "$@"; do ! grep -q "needs module" "$t" 2>/dev/null || [ -e module.txt ] || { echo "cannot load $t"; exit 2; }; done
status=0
for t in "$@"; do
  [ -e "$t" ] || continue
  sh "$t" || { echo "FAILED $t"; status=1; [ -z "$stop" ] || break; }
done
exit $status
"""
WAYS = {  # how a repo can be set up: (commands.failures, commands.proof, commands.baseline)
    "bare": (0, 0, 0), "names": (1, 0, 0), "baseline": (1, 0, 1),
    "proof": (0, 1, 0), "proof names": (1, 1, 0), "proof baseline": (1, 1, 1)}
UNLOADABLE = "# needs module\ntrue\n"  # the change adds module.txt, so it loads and passes on the branch


def every(status, **but):
    return {**dict.fromkeys(WAYS, status), **{way.replace("_", " "): other for way, other in but.items()}}


@pytest.mark.parametrize("old, new, runs, expected", [
    # the runner works on the base, and an older test passes there
    ("true\n", WANTS_TWO, True, every("proved")),
    ("true\n", UNLOADABLE, True, every("proved")),  # ordinary red-first work: the module it tests is new
    ("true\n", PASSES, True, every("not_red")),
    # an older test fails there: only a name tells the two apart
    ("false\n", WANTS_TWO, True, every("proved", bare="blocked", proof="blocked")),
    ("false\n", UNLOADABLE, True, every("blocked")),
    ("false\n", PASSES, True, every("not_red", bare="blocked")),
    # there is no older test: an exit code cannot show that the runner can run one
    (None, WANTS_TWO, True, every("proved", bare="blocked", proof="blocked")),
    (None, UNLOADABLE, True, every("blocked")),
    (None, PASSES, True, every("not_red")),
    # the runner stops before any test, because the change adds what it needs
    ("true\n", PASSES, False, every("blocked")),
    ("true\n", WANTS_TWO, False, every("blocked")),
    (None, PASSES, False, every("blocked")),
    (None, WANTS_TWO, False, every("blocked")),
], ids=[f"{old}-{new}" for old in ("green", "red", "none") for new in ("fails", "unloadable", "passes")]
       + ["no-runner-green-passes", "no-runner-green-fails", "no-runner-none-passes", "no-runner-none-fails"])
def test_proved_needs_evidence_that_a_changed_test_failed(git_repo, branch, old, new, runs, expected):
    seed = {"run.sh": LOADS, **({"runner.txt": "x\n"} if runs else {}), **({"tests/test_old.sh": old} if old else {})}
    made = branch({"value.txt": "2\n", "module.txt": "x\n", "runner.txt": "new\n", "tests/test_value.sh": new}, seed=seed)
    known, found = ["tests/test_old.sh"] if old == "false\n" else [], {}
    for way, (named, alone, listed) in WAYS.items():
        commands = {"test": "sh run.sh", "lint": "", "e2e": "", "failures": NAMED if named else "",
                    "proof": "sh run.sh {files}" if alone else ""}
        (git_repo.path / config.FILE).write_text(json.dumps({"commands": commands}))
        found[way] = prove(SimpleNamespace(detail={}), git_repo, (config.load(git_repo.path), *made[1:]),
                           known=(lambda: known) if listed else None)
        if found[way].status == "blocked":
            assert "commands.failures" in found[way].why or "Make the base pass" in found[way].why, "it says what to do"
    assert {way: one.status for way, one in found.items()} == expected, {way: one.why for way, one in found.items()}


@pytest.mark.parametrize("known", [None, lambda: ["tests/test_a.sh"]], ids=["no-baseline", "baseline"])
def test_a_run_that_stops_at_its_first_failure_does_not_show_which_failures_are_old(args, git_repo, branch, known):
    seed = {"run.sh": LOADS, "runner.txt": "x\n", "tests/test_old.sh": "false\n", "tests/test_a.sh": "false\n"}
    made = branch({"value.txt": "2\n", "tests/test_a.sh": PASSES}, seed=seed, test="sh run.sh --bail", failures=NAMED)
    found = prove(args, git_repo, made, known=known)
    assert "FAILED tests/test_old.sh" in found.ran.output, "the old failure test_a.sh hid before"
    assert (found.status, found.failures) == ("blocked", []) and "--bail" in found.why, found.why


def test_the_proof_command_is_tried_on_the_nearest_older_test_of_the_same_kind(args, git_repo, branch):
    seed = {"run.sh": LOADS, "runner.txt": "x\n", "tests/test_far.sh": "true\n", "tests/sub/test_near.sh": "true\n",
            "tests/sub/test_other.py": "true\n", "tests/sub/helper.sh": "true\n"}
    made = branch({"value.txt": "2\n", "tests/sub/test_value.sh": WANTS_TWO}, seed=seed, proof="sh run.sh {files}")
    tried = []
    real = proof.run
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(proof, "run", lambda args, name, command, *more, **kw: tried.append((name, command)) or real(args, name, command, *more, **kw))
        assert prove(args, git_repo, made).status == "proved"
    assert tried == [("red-first", "sh run.sh tests/sub/test_value.sh"), ("red-first:without", "sh run.sh tests/sub/test_near.sh")]


def test_an_older_test_of_another_kind_does_not_show_that_the_runner_works(args, git_repo, branch):
    made = branch({"value.txt": "2\n", "tests/test_value.sh": WANTS_TWO}, seed={"tests/test_old.py": "true\n"}, proof=EACH)
    found = prove(args, git_repo, made)
    assert found.status == "blocked" and "no other test" in found.why


@pytest.mark.parametrize("older, new, status", [
    ("tests/conftest.py", "tests/test_value.sh", "blocked"), ("tests/data.sh", "tests/test_value.sh", "blocked"),
    ("tests/old.sh", "tests/value.sh", "proved")], ids=["conftest", "helper", "tests-without-a-test-name"])
def test_a_helper_on_the_base_is_not_an_older_test(args, git_repo, branch, older, new, status):
    made = branch({"value.txt": "2\n", new: WANTS_TWO}, seed={older: "true\n"},
                  test="status=0; for t in tests/*.sh; do [ ! -e $t ] || sh $t || status=1; done; exit $status")
    assert prove(args, git_repo, made).status == status
