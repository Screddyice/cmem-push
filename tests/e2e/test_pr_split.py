"""End to end: `cmem-push pr` on a change over the size limit, which becomes a stack of pull requests."""
import json
import subprocess

import pytest
from fakes.model_fakes import fake_router  # noqa: F401

ACTOR = {"CMEM_PUSH_ACTOR": "octo"}
URLS = ["https://github.com/acme/widget/pull/21", "https://github.com/acme/widget/pull/22"]
RUNNER = """status=0; count=0
for t in tests/test_*.sh; do
  [ -e "$t" ] || continue
  count=$((count + 1))
  sh "$t" || { echo "FAILED $t"; status=1; }
done
echo "ran $count test files"
exit $status
"""
BODY = "# a line of shell that does nothing\n" * 10
STACK = {"README.md": "# widget\n\nalpha does nothing.\n\nbeta does nothing either.\n",
         "src/alpha.sh": BODY, "tests/test_alpha.sh": "test -e src/alpha.sh\n",
         "src/beta.sh": BODY, "tests/test_beta.sh": "test -e src/beta.sh\n"}


@pytest.fixture
def change(git_repo, fake_gh, fake_router):
    """A base with a test runner and a 1,000 byte limit, and a branch feat well over it."""
    def make(files=STACK, permission="write", prs=(), seed=None, **commands):
        settings = {"commands": {"test": "sh run-tests.sh", "lint": "", "e2e": "", "failures": r"^FAILED (\S+)",
                                 **commands}, "limits": {"diff_bytes": 1000}}
        for name, content in {".cmem-push.json": json.dumps(settings), "run-tests.sh": RUNNER, **(seed or {})}.items():
            git_repo.commit(name, content, "base")
        git_repo.git("push", "-q", "origin", "main", "main:staging")
        git_repo.git("checkout", "-q", "-b", "feat")
        for name, content in files.items():
            git_repo.commit(name, content, "Add alpha and beta\n\nThe widget had neither.")
        fake_gh.rule(r"^api repos/acme/widget/collaborators/octo/permission$", {"permission": permission})
        for pr in prs:
            fake_gh.rule(rf"^pr list .*--head {pr['headRefName']} ", [pr])
        fake_gh.rule(r"^pr list ", [])
        for url in URLS:
            fake_gh.rule(r"^pr create ", url + "\n", times=1)
        fake_gh.rule(r"^pr (edit|comment) ", "")
        fake_router.set(stdout="no router answer in this test", code=1)
    return make


def pr(run_cli, git_repo, *more):
    code, out, err = run_cli("pr", "--repo", git_repo.path, "--json", *more, env=ACTOR)
    return code, json.loads(out), err


def tip(git_repo, branch):
    return (git_repo.git("ls-remote", "origin", f"refs/heads/{branch}").split() or [None])[0]


def test_a_change_over_the_limit_becomes_a_stack_of_proven_pull_requests(run_cli, git_repo, fake_gh, change):
    change()
    code, out, err = pr(run_cli, git_repo)
    assert code == 0 and out["ok"] is True, err
    parts = out["split"]["parts"]
    assert [(p["branch"], p["base"], p["files"]) for p in parts] == [
        ("feat-part-1", "staging", ["README.md", "src/alpha.sh", "tests/test_alpha.sh"]),
        ("feat-part-2", "feat-part-1", ["README.md", "src/beta.sh", "tests/test_beta.sh"])]
    assert [p["pull_request"]["url"] for p in parts] == URLS and all(p["bytes"] <= 1000 for p in parts)
    assert [tip(git_repo, p["branch"]) for p in parts] == [p["commit"] for p in parts] and tip(git_repo, "feat") is None
    assert git_repo.git("rev-parse", parts[1]["commit"] + "^{tree}") == git_repo.git("rev-parse", "feat^{tree}")
    one, two = fake_gh.calls("^pr create")
    assert "--base staging --head feat-part-1 --title Add alpha and beta (part 1 of 2)" in one["joined"]
    assert "--draft" not in one["argv"] and "--draft" in two["argv"] and "--base feat-part-1 --head feat-part-2" in two["joined"]
    assert "Part 1 of 2" in one["stdin"] and "- src/alpha.sh" in one["stdin"] and "ran 1 test files" in one["stdin"]
    assert "Part 2 of 2" in two["stdin"] and "ran 2 test files" in two["stdin"] and "failed on the base code" in two["stdin"]
    names = [step["name"] for step in out["steps"]]
    assert "part-1:test" in names and names.index("red-first") < names.index("part-1:test") < names.index("open")
    assert URLS[0] in err and URLS[1] in err and "feat-part-2" in err


def test_no_split_makes_the_size_a_failure(run_cli, git_repo, fake_gh, change):
    change()
    code, out, err = pr(run_cli, git_repo, "--no-split")
    assert code == 1 and out["gates"]["gates"]["size"] and "--no-split" in err
    assert tip(git_repo, "feat-part-1") is None and fake_gh.calls("^pr create") == []
    assert "test" not in [step["name"] for step in out["steps"]]


def test_a_change_that_fails_another_gate_is_not_split(run_cli, git_repo, fake_gh, change):
    change({name: content for name, content in STACK.items() if name != "README.md"})
    code, out, _ = pr(run_cli, git_repo)
    assert code == 1 and out["gates"]["gates"]["readme"] and out.get("split") is None and tip(git_repo, "feat-part-1") is None


def test_a_part_that_fails_alone_is_joined_to_the_next_and_the_stack_says_so(run_cli, git_repo, fake_gh, change):
    change({**STACK, "tests/test_alpha.sh": "test -e src/alpha.sh && test -e src/beta.sh\n",
            "src/gamma.sh": BODY, "tests/test_gamma.sh": "test -e src/gamma.sh\n"})
    code, out, err = pr(run_cli, git_repo)
    assert code == 0, err
    assert [p["files"][-1] for p in out["split"]["parts"]] == ["tests/test_beta.sh", "tests/test_gamma.sh"]
    assert out["split"]["parts"][0]["over"] is True and any("joined to the next" in note for note in out["split"]["notes"])
    assert "review will take it in pieces" in fake_gh.calls("^pr create")[0]["stdin"]


def test_a_reason_for_no_tests_and_the_baseline_both_reach_every_part(run_cli, git_repo, fake_gh, change):
    change({name: content for name, content in STACK.items() if not name.startswith("tests/")},
           seed={"tests/test_old.sh": "false\n"}, baseline=True, failures=r"^FAILED (\S+)")
    code, out, err = pr(run_cli, git_repo, "--no-tests-reason", "shell snippets nobody runs")
    assert code == 0 and [p["files"] for p in out["split"]["parts"]] == [["README.md", "src/alpha.sh"], ["README.md", "src/beta.sh"]], err
    assert "1 failure is also on the base" in fake_gh.calls("^pr create")[0]["stdin"], "part 1 was judged against the baseline too"


def test_a_change_that_cannot_be_split_is_one_pull_request_with_a_warning(run_cli, git_repo, fake_gh, change):
    change({**STACK, "tests/test_alpha.sh": "test -e src/alpha.sh && test -e src/beta.sh\n"})
    code, out, err = pr(run_cli, git_repo)
    assert code == 0 and out["split"] is None and out["pull_request"]["url"] == URLS[0], err
    assert "--head feat " in fake_gh.calls("^pr create")[0]["joined"] and tip(git_repo, "feat-part-1") is None
    warning = next(warning for warning in out["gates"]["warnings"] if "could not be split" in warning)
    size = out["gates"]["sections"]["size"].split(" (")[0]  # "N bytes in M files"
    assert size in warning and "limits: 1,000 bytes" in warning, warning
    fake_gh.rule(r"^api repos/acme/widget/statuses/", {})
    code, out, err = pr(run_cli, git_repo, "--check")
    assert code == 1 and out["status"]["state"] == "failure", "nothing lands the one big pull request unnoticed"
    assert "state=failure" in fake_gh.calls(r"^api repos/acme/widget/statuses/")[0]["argv"]


def test_advisory_mode_plans_the_stack_and_pushes_nothing(run_cli, git_repo, fake_gh, change):
    change(permission="read")
    code, out, err = pr(run_cli, git_repo)
    assert code == 0 and [p["pull_request"] for p in out["split"]["parts"]] == [None, None]
    assert tip(git_repo, "feat-part-1") is None and fake_gh.calls("^pr (create|edit|comment)") == []
    assert "would push feat-part-1 and feat-part-2" in err


def test_running_again_updates_the_parts_and_tells_the_pull_request_that_was_split(run_cli, git_repo, fake_gh, change):
    def open_pr(number, head, base):
        return {"number": number, "headRefName": head, "baseRefName": base, "body": "", "author": {"login": "octo"},
                "url": f"https://github.com/acme/widget/pull/{number}"}

    change(prs=[open_pr(5, "feat", "staging")])
    assert pr(run_cli, git_repo)[0] == 0
    told = fake_gh.calls("^pr comment 5")[0]["stdin"]
    assert URLS[0] in told and URLS[1] in told and "feat-part-1" in told
    first = tip(git_repo, "feat-part-2")
    git_repo.git("push", "-q", "origin", "main:refs/heads/feat-part-7")  # left over from an earlier, longer split
    fake_gh.rule(r"^pr list .*--head feat-part-2 ", [open_pr(22, "feat-part-2", "feat-part-1")], first=True)
    fake_gh.rule(r"^pr list .*--head feat-part-1 ", [open_pr(21, "feat-part-1", "staging")], first=True)
    git_repo.commit("src/beta.sh", BODY + "# fixed after review\n", "Fix beta")
    code, out, err = pr(run_cli, git_repo)
    assert code == 0 and [p["pull_request"]["created"] for p in out["split"]["parts"]] == [False, False], err
    assert len(fake_gh.calls("^pr edit 21")) == 1 and len(fake_gh.calls("^pr edit 22")) == 1
    assert len(fake_gh.calls("^pr comment 5")) == 1, "the split pull request is told once, not on every run"
    assert tip(git_repo, "feat-part-2") != first
    git_repo.git("fetch", "-q", "origin", "refs/heads/feat-part-2")
    git_repo.git("merge-base", "--is-ancestor", first, "FETCH_HEAD")  # the old tip is still in the branch: no forced push
    assert "feat-part-7" in err and any("feat-part-7" in warning for warning in out["gates"]["warnings"])


def test_when_a_part_lands_the_next_run_goes_on_with_the_parts_that_are_left(run_cli, git_repo, fake_gh, change):
    change()
    first = pr(run_cli, git_repo)[1]["split"]["parts"]
    git_repo.git("push", "-q", "origin", "main:refs/heads/feat-part-two")  # someone's own branch, not a part
    git_repo.git("checkout", "-q", "-B", "staging", "origin/staging")
    git_repo.git("merge", "-q", "--squash", first[0]["commit"])
    git_repo.git("commit", "-q", "-m", "Add alpha and beta (#21)")
    squash = git_repo.git("rev-parse", "HEAD")
    git_repo.git("push", "-q", "origin", "staging")
    git_repo.git("checkout", "-q", "feat")
    fake_gh.rule(r"^pr list .*--state merged --head feat-part-1 ", [
        {"number": 21, "url": URLS[0], "state": "MERGED", "baseRefName": "staging", "headRefName": "feat-part-1",
         "isCrossRepository": False, "mergeCommit": {"oid": squash}}], first=True)
    fake_gh.rule(r"^pr list .*--state open --head feat-part-2 ", [
        {"number": 22, "url": URLS[1], "headRefName": "feat-part-2", "baseRefName": "feat-part-1", "body": "", "isDraft": True}],
        first=True)
    fake_gh.rule(r"^pr ready 22", "")

    code, out, _ = pr(run_cli, git_repo)
    assert code == 3 and "git merge origin/staging" in out["error"] and "#21" in out["error"]
    assert tip(git_repo, "feat-part-2") == first[1]["commit"] and fake_gh.calls("^pr edit") == []

    with pytest.raises(subprocess.CalledProcessError):  # the part that landed holds some of feat's README words
        git_repo.git("merge", "-q", "-m", "Merge staging", "origin/staging")
    assert git_repo.git("diff", "--name-only", "--diff-filter=U") == "README.md"
    git_repo.git("checkout", "--ours", "README.md")
    git_repo.git("commit", "-q", "-a", "-m", "Merge staging")
    code, out, err = pr(run_cli, git_repo)
    assert code == 0, err
    part, = out["split"]["parts"]
    assert (part["number"], part["branch"], part["base"]) == (2, "feat-part-2", "staging")
    assert part["files"] == ["README.md", "src/beta.sh", "tests/test_beta.sh"] and out["split"]["landed"][0]["pull_request"] == 21
    assert part["pull_request"] == {"number": 22, "url": URLS[1], "created": False, "draft": False,
                                    "retargeted": "feat-part-1", "readied": True}
    assert tip(git_repo, "feat-part-2") == part["commit"] and len(fake_gh.calls("^pr create")) == 2, "nothing was opened twice"
    assert git_repo.git("diff", "--name-only", "origin/staging", part["commit"]).split() == part["files"]
    git_repo.git("merge-base", "--is-ancestor", first[1]["commit"], part["commit"])
    told = [call for call in fake_gh.calls("^pr edit 22") if "--body-file" in call["argv"]][0]["stdin"]
    assert "Part 2 of 2" in told and "In staging already: #21" in told
    assert "moved from feat-part-1 to staging, marked ready for review" in err and "still has" not in err


def test_a_change_that_fits_again_is_one_pull_request_and_names_the_old_parts(run_cli, git_repo, fake_gh, change):
    change({name: text for name, text in STACK.items() if "beta" not in name})
    git_repo.git("push", "-q", "origin", "main:refs/heads/feat-part-1")
    code, out, err = pr(run_cli, git_repo)
    assert code == 0 and out["split"] is None and out["pull_request"]["created"] is True, err
    assert any("feat-part-1" in warning for warning in out["gates"]["warnings"])


def test_a_part_that_fails_a_gate_of_its_own_is_named(run_cli, git_repo, fake_gh, change):
    change({**STACK, "README.md": "# widget\n\nNow with alpha and beta, at last.\n"})  # one sentence for two parts
    code, out, err = pr(run_cli, git_repo)
    assert code == 0 and list(out["split"]["parts"][0]["gates"]) == ["readme"] and out["split"]["parts"][1]["gates"] == {}
    assert len(out["split"]["warnings"]) == 1 and "warning: part 1 fails a diff gate of its own" in err and "gates.readme" in err
