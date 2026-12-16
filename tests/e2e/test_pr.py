"""End to end: `cmem-push pr` from a branch to an open pull request, against a throwaway repo and the fake gh."""
import json

import pytest

from cmem_push import ledger

ACTOR = {"CMEM_PUSH_ACTOR": "octo"}
URL = "https://github.com/acme/widget/pull/12"
RUNNER = """status=0; count=0
for t in tests/test_*.sh; do
  [ -e "$t" ] || continue
  count=$((count + 1))
  sh "$t" || { echo "FAILED $t"; status=1; }
done
echo "ran $count test files"
exit $status
"""
TEST = {"test": "sh run-tests.sh", "lint": "", "e2e": "", "failures": r"^FAILED (\S+)"}
GOOD = {"value.txt": "2\n", "tests/test_value.sh": "grep -q 2 value.txt\n", "README.md": "# widget\n\nThe value is 2.\n"}


@pytest.fixture
def change(git_repo, fake_gh):
    """change(files, commands, ...) puts the settings, a test runner and value.txt = 1 on the base, and
    the files on the branch feat. Returns the head commit."""
    def make(files=GOOD, commands=TEST, permission="write", seed=None, prs=(), **settings):
        base = {".cmem-push.json": json.dumps({"commands": commands, **settings}), "run-tests.sh": RUNNER,
                "value.txt": "1\n", **(seed or {})}
        for name, content in base.items():
            git_repo.commit(name, content, "base")
        git_repo.git("push", "-q", "origin", "main", "main:staging")
        git_repo.git("checkout", "-q", "-b", "feat")
        for name, content in files.items():
            head = git_repo.commit(name, content, f"Set {name}\n\nThe value was wrong.")
        fake_gh.rule(r"^api repos/acme/widget/collaborators/octo/permission$", {"permission": permission})
        fake_gh.rule(r"^pr list ", list(prs))
        fake_gh.rule(r"^pr create ", URL + "\n")
        fake_gh.rule(r"^pr edit ", "")
        return head
    return make


def pr(run_cli, git_repo, *more):
    code, out, err = run_cli("pr", "--repo", git_repo.path, "--json", *more, env=ACTOR)
    return code, json.loads(out), err


def pushed(git_repo, branch="feat"):
    return git_repo.git("ls-remote", "origin", f"refs/heads/{branch}").split()[:1]


def step_names(out):
    return [step["name"] for step in out["steps"]]


def test_a_proven_change_is_pushed_and_its_pull_request_opened(run_cli, git_repo, fake_gh, change):
    head = change()
    code, out, err = pr(run_cli, git_repo)
    assert code == 0 and out["ok"] is True, err
    assert out["pull_request"] == {"number": 12, "url": URL, "created": True, "draft": False,
                                   "retargeted": None, "readied": False}
    assert pushed(git_repo) == [head]
    made = fake_gh.calls("^pr create")[0]
    assert "--base staging --head feat --title Set value.txt" in made["joined"] and "--draft" not in made["argv"]
    for said in ("## What changes", "The value was wrong.", "`sh run-tests.sh` passed", "ran 1 test files",
                 "FAILED tests/test_value.sh", "failed on the base code", "Diff gates: passed"):
        assert said in made["stdin"], said
    assert out["proof"]["status"] == "proved" and [r["outcome"] for r in out["ran"]] == ["skipped", "skipped", "ok", "skipped"]
    assert step_names(out) == ["gate:size", "gate:paths", "gate:readme", "gate:patterns", "gate:secrets", "gate:debug",
                               "lint", "typecheck", "test", "e2e", "red-first", "open"]
    assert out["seconds"] >= sum(step["seconds"] for step in out["steps"] if step["name"] == "test")
    assert URL in err and "test:" in err and "total" in err
    row = ledger.last("pr")
    assert row["outcome"] == "ok" and row["sha"] == head and row["branch"] == "feat"
    assert row["detail"]["pull_request"]["number"] == 12 and row["detail"]["diff_bytes"] > 100


def test_a_file_that_was_never_committed_cannot_make_the_tests_pass(run_cli, git_repo, fake_gh, change):
    change({**GOOD, "tests/test_value.sh": "grep -q 2 value.txt && test -e local-only.txt\n"})
    (git_repo.path / "local-only.txt").write_text("on this machine only\n")
    code, out, err = pr(run_cli, git_repo)
    assert code == 1 and out["ran"][2]["outcome"] == "failed" and "FAILED tests/test_value.sh" in out["ran"][2]["output"]
    assert pushed(git_repo) == [] and fake_gh.calls("^pr (create|edit)") == []
    assert "not part of this pull request" in err, "the uncommitted file is pointed out"


def test_a_failing_lint_stops_the_run_before_the_tests(run_cli, git_repo, fake_gh, change):
    change(commands={**TEST, "lint": "echo bad style; exit 1"})
    code, out, _ = pr(run_cli, git_repo)
    assert code == 1 and [r["outcome"] for r in out["ran"]][:3] == ["failed", "skipped", "skipped"]
    assert "red-first" not in step_names(out) and pushed(git_repo) == []


def test_a_test_command_that_cannot_start_is_blocked_not_failed(run_cli, git_repo, fake_gh, change):
    change(commands={**TEST, "test": "no-such-test-runner"})
    code, out, _ = pr(run_cli, git_repo)
    assert code == 3 and out["ok"] is False and pushed(git_repo) == [] and ledger.last("pr")["outcome"] == "blocked"


def test_a_failed_gate_stops_the_run_before_anything_is_run(run_cli, git_repo, fake_gh, change):
    change({name: content for name, content in GOOD.items() if name != "README.md"})
    code, out, err = pr(run_cli, git_repo)
    assert code == 1 and out["gates"]["gates"]["readme"] and "test" not in step_names(out)
    assert "readme: FAILED" in err and pushed(git_repo) == []


def test_tests_that_pass_without_the_change_prove_nothing(run_cli, git_repo, fake_gh, change):
    change({**GOOD, "tests/test_value.sh": "test -s value.txt\n"})
    code, out, err = pr(run_cli, git_repo)
    assert code == 1 and out["proof"]["status"] == "not_red" and "pass on the base code" in err
    assert pushed(git_repo) == [] and fake_gh.calls("^pr create") == []


def test_production_code_without_a_test_fails_at_once_unless_a_reason_is_given(run_cli, git_repo, fake_gh, change):
    change({name: content for name, content in GOOD.items() if not name.startswith("tests/")})
    code, out, err = pr(run_cli, git_repo)
    assert code == 1 and out["proof"]["status"] == "no_tests" and "test" not in step_names(out), "nothing was run first"
    assert "--no-tests-reason" in err
    code, out, _ = pr(run_cli, git_repo, "--no-tests-reason", "the value is only read by people")
    assert code == 0 and out["proof"]["status"] == "waived"
    assert "No test proves this change: the value is only read by people" in fake_gh.calls("^pr create")[0]["stdin"]


def test_an_open_pull_request_is_updated_and_keeps_what_a_person_wrote(run_cli, git_repo, fake_gh, change):
    mine = {"number": 7, "headRefName": "feat", "baseRefName": "staging", "body": "Closes ENG-1",
            "url": "https://github.com/acme/widget/pull/7", "author": {"login": "octo"}}
    change(prs=[mine])
    code, out, _ = pr(run_cli, git_repo)
    assert code == 0 and out["pull_request"]["number"] == 7 and out["pull_request"]["created"] is False
    edit = fake_gh.calls("^pr edit 7")[0]
    assert edit["stdin"].startswith("Closes ENG-1\n\n<!-- cmem-push:pr -->") and "--title" not in edit["argv"]
    assert fake_gh.calls("^pr create") == []
    pr(run_cli, git_repo, "--title", "fix: the value")
    assert "--title fix: the value" in fake_gh.calls("^pr edit 7")[1]["joined"], "a title you give replaces the old one"


def test_an_open_pull_request_into_another_branch_is_moved_to_the_base_you_name(run_cli, git_repo, fake_gh, change):
    mine = {"number": 7, "headRefName": "feat", "baseRefName": "main", "body": "", "isDraft": False,
            "url": "https://github.com/acme/widget/pull/7", "author": {"login": "octo"}}
    change(prs=[mine])
    code, out, err = pr(run_cli, git_repo, "--base", "staging", "--draft")
    assert code == 0 and out["pull_request"]["retargeted"] == "main" and out["pr"] == 7, err
    assert "--base staging" in fake_gh.calls("^pr edit 7")[0]["joined"] and fake_gh.calls("^pr create") == []
    assert "moved from main to staging" in err and "--draft changed nothing" in err


def test_draft_and_the_words_you_give_go_into_the_pull_request(run_cli, git_repo, fake_gh, change):
    change()
    code, _, _ = pr(run_cli, git_repo, "--draft", "--title", "fix: the value", "--what", "The value is 2 now.",
                    "--why", "It was 1.")
    made = fake_gh.calls("^pr create")[0]
    assert code == 0 and "--draft" in made["argv"] and "--title fix: the value" in made["joined"]
    assert "The value is 2 now." in made["stdin"] and "It was 1." in made["stdin"] and "The value was wrong." not in made["stdin"]


def test_advisory_mode_proves_the_change_and_changes_nothing(run_cli, git_repo, fake_gh, change):
    change(permission="read")
    code, out, err = pr(run_cli, git_repo)
    assert code == 0 and out["mode"] == "advisory" and out["pull_request"] is None and out["proof"]["status"] == "proved"
    assert pushed(git_repo) == [] and fake_gh.calls("^pr (create|edit)") == []
    assert "would push feat" in err and "open a pull request into staging" in err


BASELINE = {**TEST, "baseline": True, "failures": r"^FAILED (\S+)"}


def test_a_failure_the_base_already_has_does_not_fail_the_change(run_cli, git_repo, fake_gh, change):
    change(commands=BASELINE, seed={"tests/test_old.sh": "false\n"})
    code, out, err = pr(run_cli, git_repo)
    assert code == 0 and out["baseline"]["known"] == ["tests/test_old.sh"] and out["proof"]["failures"] == ["tests/test_value.sh"], err
    assert "also fail on the base" in fake_gh.calls("^pr create")[0]["stdin"]
    assert step_names(out).count("baseline") == 1, "the base is run once and then read from the ledger"


def test_a_new_failure_fails_the_change_even_on_a_red_base(run_cli, git_repo, fake_gh, change):
    change({**GOOD, "tests/test_more.sh": "false\n"}, commands=BASELINE, seed={"tests/test_old.sh": "false\n"})
    code, out, _ = pr(run_cli, git_repo)
    assert code == 1 and out["baseline"]["new"] == ["tests/test_more.sh"] and pushed(git_repo) == []
    assert "rerun" in step_names(out), "the new failure was run again before it counted"


def test_the_base_is_fetched_before_the_change_is_measured(run_cli, git_repo, fake_gh, change):
    change()
    git_repo.git("push", "-q", "origin", "main:release")
    git_repo.git("update-ref", "-d", "refs/remotes/origin/release")
    code, out, err = pr(run_cli, git_repo, "--base", "release")
    assert code == 0 and "--base release" in fake_gh.calls("^pr create")[0]["joined"], err


def test_pr_needs_a_branch_of_its_own(run_cli, git_repo, fake_gh, change):
    change()
    git_repo.git("checkout", "-q", "--detach")
    code, out, _ = pr(run_cli, git_repo)
    assert code == 2 and "branch" in out["error"]
    git_repo.git("checkout", "-q", "main")
    git_repo.commit("value.txt", "3\n", "work done straight on the base branch")
    code, out, _ = pr(run_cli, git_repo, "--base", "main")
    assert code == 2 and "Make a branch" in out["error"] and fake_gh.calls("^pr (create|edit)") == []


def test_no_title_and_no_commit_message_to_take_one_from_is_a_usage_error(run_cli, git_repo, fake_gh, change):
    change()
    git_repo.git("checkout", "-q", "-b", "silent", "main")
    git_repo.git("checkout", "-q", "feat", "--", ".")  # the same proven change, in one commit with no message
    git_repo.git("commit", "-q", "--allow-empty-message", "-m", "")
    code, out, err = pr(run_cli, git_repo)
    assert code == 2 and "--title" in out["error"] and "Traceback" not in err, (out, err)
    assert pushed(git_repo, "silent") == [] and fake_gh.calls("^pr (create|edit)") == []


def test_a_key_in_a_commit_message_or_the_title_stops_the_run_before_anything_leaves(run_cli, git_repo, fake_gh, change):
    key = "AKIA" + "ABCDEFGHIJKLMNOP"  # built here so this file never holds a line the gate would stop
    change()
    code, out, err = pr(run_cli, git_repo, "--title", f"Use {key}")
    assert code == 1 and "--title" in out["error"] and key not in json.dumps(out) + err
    git_repo.git("commit", "-q", "--allow-empty", "-m", "More", "-m", f"Tried with {key}")
    code, out, err = pr(run_cli, git_repo)
    assert code == 1 and "commit message" in out["error"] and "More" in out["error"] and key not in json.dumps(out) + err
    assert pushed(git_repo) == [] and fake_gh.calls("^pr (create|edit)") == [] and not (ledger.last("pr") or {}).get("detail", {}).get("pull_request")
