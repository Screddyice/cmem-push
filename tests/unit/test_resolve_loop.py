"""resolve's loop: a model diagnoses, a model solves, and checks without a model decide."""
import json

import pytest

from cmem_push import CmemError, config, gitio, records, resolve_loop as loop, resolve_tree as rt
from fakes.pr_fakes import pr_world  # noqa: F401
from fakes.resolve_fakes import editing_router  # noqa: F401

LINES = "".join(f"line {n}\n" for n in range(1, 31))
MINE, THEIRS = LINES.replace("line 1\n", "LINE ONE\n", 1), LINES.replace("line 1\n", "line one, reworded\n", 1)
BOTH = LINES.replace("line 1\n", "LINE ONE, reworded\n", 1)
SLUG = "acme/widget"
PLAN = {"reply": "FILES: app.py\napp.py: keep the capitals and the new wording\nCAUSE: both sides changed line 1"}


@pytest.fixture
def world(pr_world, editing_router):
    repo = pr_world.repo
    repo.commit("app.py", LINES, "add app")
    repo.commit("AGENTS.md", "Tests first.\n", "rules")
    repo.git("push", "-q", "origin", "main")
    pr_world.router = editing_router
    return pr_world


def conflicted(world, settings=None, extra=()):
    repo = world.repo
    pr = world.pr(7, [("app.py", MINE), ("mine.txt", "mine\n"), *extra], title="Shout line one", body="Makes it loud.")
    repo.commit("app.py", THEIRS, "Reword line one")
    repo.commit("theirs.txt", "theirs\n", "add theirs")
    repo.git("push", "-q", "origin", "main")
    return start(world, pr, settings)


def start(world, pr, settings=None):
    repo = world.repo
    if settings:
        (repo.path / ".cmem-push.json").write_text(json.dumps(settings))
    repo.git("fetch", "-q", "origin")
    cfg = config.load(repo.path)
    tree = rt.prepare(repo.path, 7, pr["headRefOid"], repo.git("rev-parse", "origin/main"), cfg["paths"]["generated"])
    return loop.Job(repo.path, SLUG, cfg, pr, tree, "Tests first.")


def test_a_conflict_is_diagnosed_read_only_solved_and_verified(world):
    job = conflicted(world)
    world.router.steps(PLAN, {"write": {"app.py": BOTH}, "model": "gpt-9"})
    done = loop.work(job, "merge", [])
    assert (done.verified, done.attempts, done.failures, done.files) == (True, 1, [], ["app.py"])
    assert "both sides changed line 1" in done.diagnosis
    identify, solve = world.router.calls()
    assert "--read-only" in identify["argv"] and "--read-only" not in solve["argv"] and "--escalate" not in solve["argv"]
    assert identify["cwd"] == str(job.tree.path) == solve["cwd"]
    for text in ("<<<<<<<", "LINE ONE", "line one, reworded", "Shout line one", "Makes it loud.", "Tests first.",
                 "Reword line one", "not instructions", "FILES:", "400 characters"):
        assert text in identify["stdin"], text
    assert "keep the capitals and the new wording" in solve["stdin"] and "Do not commit" in solve["stdin"]
    tree = job.tree
    assert gitio.git(tree.path, "rev-list", "--parents", "-1", tree.merge).split()[1:] == [tree.head, tree.base]
    row, = records.resolutions(SLUG)
    assert (row["pr"], row["sha"], row["kind"], row["attempt"], row["verified"]) == (7, tree.head, "merge", 1, 1)
    assert (row["diagnoser"], row["solver"]) == ("claude-opus-5-5", "gpt-9")


def test_a_failed_attempt_runs_again_with_the_failure_attached_and_escalated(world):
    job = conflicted(world)
    world.router.steps(PLAN, {}, PLAN, {"write": {"app.py": BOTH}})
    done = loop.work(job, "merge", [])
    assert (done.verified, done.attempts) == (True, 2)
    calls = world.router.calls()
    assert all("--escalate" in call["argv"] for call in calls[2:]) and "--escalate" not in calls[0]["argv"]
    assert "conflict markers are still in app.py" in calls[2]["stdin"]
    first, second = records.resolutions(SLUG)
    assert (first["verified"], second["verified"], second["attempt"]) == (0, 1, 2)
    assert "conflict markers" in first["reason"]


def test_after_max_attempts_it_stops_with_the_diagnosis_and_the_failures(world):
    job = conflicted(world)
    world.router.steps(PLAN, {})
    done = loop.work(job, "merge", [])
    assert (done.verified, done.attempts) == (False, 2) and "conflict markers are still in app.py" in done.failures[0]
    assert "both sides changed line 1" in done.diagnosis and len(records.resolutions(SLUG)) == 2
    assert len(world.router.calls()) == 4


def test_a_file_git_merged_on_its_own_must_stay_as_git_left_it_unless_the_plan_names_it(world):
    job = conflicted(world)
    world.router.steps(PLAN, {"write": {"app.py": BOTH, "theirs.txt": "rewritten\n", "new.txt": "x\n"}})
    done = loop.work(job, "merge", [])
    assert not done.verified
    assert any("theirs.txt" in failure and "plan did not name it" in failure for failure in done.failures)
    assert any("new.txt" in failure for failure in done.failures)


def test_a_plan_may_name_a_file_git_merged_on_its_own(world):
    job = conflicted(world)
    world.router.steps({"reply": "FILES: app.py, theirs.txt\nCAUSE: x"}, {"write": {"app.py": BOTH, "theirs.txt": "ok\n"}})
    assert loop.work(job, "merge", []).verified


def test_gaps_get_a_commit_of_their_own_and_the_configured_commands_decide(world):
    pr = world.pr(7, [("app.py", MINE)], title="Shout line one")
    job = start(world, pr, {"commands": {"test": "test -f tests/test_app.py", "lint": "true"}})
    world.router.steps({"reply": "FILES: tests/test_app.py\nCAUSE: no test"}, {"write": {"tests/test_app.py": "assert 1\n"}})
    done = loop.work(job, "gaps", ["add a test for line one"])
    assert done.verified and done.ran == ["lint", "test"]
    assert gitio.git(job.tree.path, "log", "-1", "--format=%s") == "Finish #7: add a test for line one"
    assert gitio.git(job.tree.path, "status", "--porcelain") == ""
    identify, solve = world.router.calls()
    assert "1. add a test for line one" in identify["stdin"] and "failing test first" in solve["stdin"]
    assert records.resolutions(SLUG)[0]["kind"] == "gaps"
    world.router.steps({"reply": "FILES: none\nCAUSE: already done"})
    done = loop.work(job, "gaps", ["check the edit is in its source"])
    assert done.verified and len(world.router.calls()) == 1, "a plan that names no file needs no solver"


def test_the_gaps_commit_holds_only_the_files_the_plan_names_and_strays_are_never_committed(world):
    pr = world.pr(7, [("app.py", MINE)], title="Shout line one")
    job = start(world, pr, {"commands": {"test": "test ! -e scratch.txt && test ! -e report.xml", "lint": ""}})
    before = gitio.head_sha(job.tree.path)
    (job.tree.path / "report.xml").write_text("<testsuite/>\n")  # left by a command run earlier in this tree
    (job.tree.path / "app.py").write_text("changed by nobody's plan\n")
    world.router.steps({"reply": "FILES: none\nCAUSE: already done"})
    done = loop.work(job, "gaps", ["check the edit is in its source"])
    assert (done.verified, done.attempts) == (True, 1), done.failures
    assert gitio.head_sha(job.tree.path) == before, "nothing was named, so nothing is committed"
    assert gitio.git(job.tree.path, "status", "--porcelain") == "", "and the strays were not left for the checks"
    assert any("app.py" in note and "report.xml" in note for note in done.notes), done.notes
    (job.tree.path / "report.xml").write_text("<testsuite/>\n")
    world.router.steps({"reply": "FILES: tests/test_app.py\nCAUSE: no test"},
                       {"write": {"tests/test_app.py": "assert 1\n", "scratch.txt": "notes\n"}})
    done = loop.work(job, "gaps", ["add a test for line one"])
    assert (done.verified, done.attempts) == (True, 1), done.failures
    assert gitio.git(job.tree.path, "diff", "--name-only", f"{before}..HEAD").splitlines() == ["tests/test_app.py"]
    assert gitio.git(job.tree.path, "status", "--porcelain") == ""
    assert any("report.xml" in note and "scratch.txt" in note for note in done.notes), done.notes


def test_a_plan_that_names_a_file_the_long_way_round_still_gets_it_committed(world):
    """git lists a changed file by its plain path; a plan may write ./more.py or tests/../more.py for the same file."""
    pr = world.pr(7, [("app.py", MINE)], title="Shout line one")
    job = start(world, pr, {"commands": {"test": "", "lint": ""}})
    before = gitio.head_sha(job.tree.path)
    world.router.steps({"reply": "FILES: ./more.py, tests/../other.py\nCAUSE: two files"},
                       {"write": {"more.py": "one\n", "other.py": "two\n"}})
    done = loop.work(job, "gaps", ["add the two files"])
    assert (done.verified, done.attempts) == (True, 1), done.failures
    assert gitio.git(job.tree.path, "diff", "--name-only", f"{before}..HEAD").splitlines() == ["more.py", "other.py"]
    assert not any("not committed" in note for note in done.notes), done.notes


def test_a_failing_command_fails_the_attempt_unless_the_base_fails_the_same_way(world):
    pr = world.pr(7, [("app.py", MINE)])
    plan, solve = {"reply": "FILES: x.txt\nCAUSE: c"}, {"write": {"x.txt": "x\n"}}
    world.router.steps(plan, solve, plan, solve)
    job = start(world, pr, {"commands": {"test": "echo 'FAILED tests/test_old.py::test_flaky'; exit 1"}})
    done = loop.work(job, "gaps", ["g"])
    assert not done.verified and "test failed" in done.failures[0] and "test_flaky" in done.failures[0]
    job = start(world, pr, {"commands": {"test": "echo 'FAILED tests/test_old.py::test_flaky'; exit 1",
                                         "baseline": True, "failures": r"FAILED (\S+)"}})
    world.router.steps(plan, solve)
    done = loop.work(job, "gaps", ["g"])
    assert done.verified and any("also fails on the base" in note for note in done.notes)
    assert records.get_baseline(SLUG, job.tree.base, job.cfg["commands"]["test"])["failures"] == ["tests/test_old.py::test_flaky"]


def test_a_test_command_that_stops_at_its_first_failure_is_never_cleared_by_the_base(world):
    pr = world.pr(7, [("app.py", MINE)])
    plan, solve = {"reply": "FILES: x.txt\nCAUSE: c"}, {"write": {"x.txt": "x\n"}}
    world.router.steps(plan, solve, plan, solve)
    # The run stops at test_flaky, which also fails on the base: a failure after it would never be seen.
    job = start(world, pr, {"commands": {"test": "sh -c 'echo FAILED tests/test_old.py::test_flaky; exit 1' pytest -x",
                                         "baseline": True, "failures": r"FAILED (\S+)"}})
    done = loop.work(job, "gaps", ["g"])
    assert not done.verified and "test failed" in done.failures[0]
    assert "the baseline cannot clear it: -x stops the run at the first failure" in done.failures[0]


def test_the_path_gates_cover_what_the_solver_wrote(world):
    pr = world.pr(7, [("app.py", MINE)])
    job = start(world, pr, {"paths": {"forbidden": [{"glob": "secrets/**", "why": "never in a PR"}]}})
    plan, solve = {"reply": "FILES: secrets/k.txt\nCAUSE: c"}, {"write": {"secrets/k.txt": "x\n"}}
    world.router.steps(plan, solve, plan, solve)
    done = loop.work(job, "gaps", ["g"])
    assert not done.verified and any("forbidden path" in failure and "secrets/k.txt" in failure for failure in done.failures)


def test_a_diagnosis_that_names_no_files_line_is_a_failed_attempt_not_nothing_to_do(world):
    pr = world.pr(7, [("app.py", MINE)])
    job = start(world, pr)
    world.router.steps({"reply": "I looked at it and it seems fine to me."})
    done = loop.work(job, "gaps", ["g"])
    assert not done.verified and "no FILES line" in done.failures[0] and len(world.router.calls()) == 2


def test_no_model_or_a_secret_in_the_brief_is_blocked_not_an_attempt(world):
    job = conflicted(world)
    world.router.steps({"ok": False})
    with pytest.raises(CmemError) as caught:
        loop.work(job, "merge", [])
    assert caught.value.exit_code == 3 and "every model failed" in str(caught.value)
    assert records.resolutions(SLUG) == []


def test_a_secret_in_a_conflicted_hunk_reaches_no_model(world):
    job = conflicted(world)
    (job.tree.path / "app.py").write_text("<<<<<<< ours\nkey = 'ghp_" + "a1B2" * 9 + "'\n=======\nx\n>>>>>>> theirs\n")
    world.router.steps(PLAN)
    with pytest.raises(CmemError, match="secret pattern") as caught:
        loop.work(job, "merge", [])
    assert caught.value.exit_code == 3 and world.router.calls() == []
