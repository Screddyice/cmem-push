"""End to end: `cmem-push pr --check`, the diff gates alone, as CI runs them."""
import json

import pytest

ACTOR = {"CMEM_PUSH_ACTOR": "octo"}
PERMISSION = r"^api repos/acme/widget/collaborators/octo/permission$"
STATUS = r"^api repos/acme/widget/statuses/"
GOOD = {"README.md": "# widget\n\nNow with local times.\n", "src/app.py": "ZONE = 'local'\n",
        "tests/test_app.py": "def test_zone():\n    assert True\n"}


@pytest.fixture
def change(git_repo, fake_gh):
    """change(files, settings, permission) puts the settings on the base and the files on the branch feat."""
    def make(files=GOOD, settings=None, permission="write"):
        git_repo.commit(".cmem-push.json", json.dumps(settings or {}), "settings")
        git_repo.git("push", "-q", "origin", "main", "main:staging")
        git_repo.git("fetch", "-q", "origin")
        git_repo.git("checkout", "-q", "-b", "feat")
        for name, content in files.items():
            head = git_repo.commit(name, content, f"change {name}")
        fake_gh.rule(PERMISSION, {"permission": permission})
        fake_gh.rule(r"^pr list ", [])
        fake_gh.rule(STATUS, {})
        return head
    return make


def check(run_cli, git_repo, *more):
    code, out, err = run_cli("pr", "--check", "--repo", git_repo.path, "--json", *more, env=ACTOR)
    return code, json.loads(out), err


def test_a_change_that_passes_every_gate_gets_a_green_size_status(run_cli, git_repo, fake_gh, change):
    head = change()
    code, out, err = check(run_cli, git_repo)
    assert code == 0 and out["ok"] is True, err
    assert (out["mode"], out["base"], out["branch"], out["head"]) == ("full", "staging", "feat", head)
    assert out["gates"]["gates"] == {name: [] for name in ("size", "paths", "readme", "patterns", "secrets", "debug")}
    assert out["status"]["state"] == "success" and out["status"]["set"] is True
    sent = fake_gh.calls(STATUS)
    assert len(sent) == 1 and sent[0]["argv"][1] == f"repos/acme/widget/statuses/{head}"
    assert "state=success" in sent[0]["argv"] and "context=cmem-push/size" in sent[0]["argv"]
    assert any(arg.startswith("description=") and "bytes in 3 files" in arg for arg in sent[0]["argv"])
    assert [step["name"] for step in out["steps"]][:2] == ["gate:size", "gate:paths"]
    assert "size: passed" in err and "cmem-push/size: success" in err


def test_a_change_over_the_limit_fails_and_the_status_says_so(run_cli, git_repo, fake_gh, change):
    change(settings={"limits": {"diff_bytes": 200}})
    code, out, err = check(run_cli, git_repo)
    assert code == 1 and out["ok"] is False
    assert len(out["gates"]["gates"]["size"]) == 1 and "limits.diff_bytes" in out["gates"]["gates"]["size"][0]
    assert "state=failure" in fake_gh.calls(STATUS)[0]["argv"]
    assert "size: FAILED" in err and "limits.diff_bytes" in err


def test_another_gate_failing_fails_the_run_but_not_the_size_status(run_cli, git_repo, fake_gh, change):
    change({"src/app.py": "ZONE = 'local'\n    breakpoint()\n"})
    code, out, err = check(run_cli, git_repo)
    assert code == 1 and out["gates"]["gates"]["readme"] and out["gates"]["gates"]["debug"]
    assert "state=success" in fake_gh.calls(STATUS)[0]["argv"], "the status is about size and nothing else"
    assert "readme: FAILED" in err and "debug: FAILED" in err


def test_the_change_is_measured_from_where_the_branch_left_the_base(run_cli, git_repo, fake_gh, change):
    change()
    git_repo.git("checkout", "-q", "main")
    git_repo.commit("big.txt", "x" * 50_000 + "\n", "someone else's work lands on the base")
    git_repo.git("push", "-q", "origin", "main:staging")
    git_repo.git("fetch", "-q", "origin")
    git_repo.git("checkout", "-q", "feat")
    code, out, _ = check(run_cli, git_repo)
    assert code == 0 and "in 3 files" in out["gates"]["sections"]["size"]


def test_advisory_mode_checks_and_sets_nothing(run_cli, git_repo, fake_gh, change):
    change(permission="read")
    code, out, err = check(run_cli, git_repo)
    assert code == 0 and out["mode"] == "advisory"
    assert out["status"] == {**out["status"], "state": "success", "set": False}
    assert fake_gh.calls(STATUS) == [] and "would set cmem-push/size: success" in err


def test_a_permission_that_cannot_be_read_is_blocked(run_cli, git_repo, fake_gh, change):
    change()
    fake_gh.rule(PERMISSION, stderr="HTTP 500", code=1, first=True)
    code, out, _ = check(run_cli, git_repo)
    assert code == 3 and out["ok"] is False and fake_gh.calls(STATUS) == []


def test_in_ci_the_commit_and_the_base_are_named_and_no_branch_is_needed(run_cli, git_repo, fake_gh, change):
    head = change()
    git_repo.commit("later.txt", "pushed after\n", "not the commit CI was asked about")
    assert check(run_cli, git_repo, "--head", head)[1]["branch"] is None, "a named commit is not the branch's"
    git_repo.git("checkout", "-q", "--detach")
    code, out, err = check(run_cli, git_repo, "--base", "staging", "--head", head)
    assert code == 0 and out["head"] == head and out["branch"] is None, err
    assert fake_gh.calls(STATUS)[-1]["argv"][1].endswith(head) and fake_gh.calls("^pr list") == []


def test_a_protected_file_is_a_warning_and_the_author_is_the_pull_requests(run_cli, git_repo, fake_gh, change):
    rules = {"paths": {"protected": [{"glob": "infra/**", "why": "production settings", "owners": ["maria"]}]}}
    change({**GOOD, "infra/prod.tf": "x = 1\n"}, rules)
    code, out, _ = check(run_cli, git_repo)
    assert code == 0 and len(out["gates"]["warnings"]) == 1 and "paths.protected" in out["gates"]["warnings"][0]
    fake_gh.rule(r"^pr list ", [{"number": 7, "headRefName": "feat", "baseRefName": "staging", "url": "u", "body": "",
                                 "author": {"login": "Maria"}}], first=True)
    code, out, _ = check(run_cli, git_repo)
    assert code == 0 and out["gates"]["warnings"] == [] and out["pr"] == 7


def test_the_base_is_the_open_pull_requests_base(run_cli, git_repo, fake_gh, change):
    change()
    fake_gh.rule(r"^pr list ", [{"number": 7, "headRefName": "feat", "baseRefName": "main", "url": "u", "body": "",
                                 "author": {"login": "octo"}}], first=True)
    assert check(run_cli, git_repo)[1]["base"] == "main"


@pytest.mark.parametrize("flags, said", [
    (["--base", "nowhere"], "origin/nowhere"),
    (["--head", "no-such-commit"], "--head"),
    (["--base", "main", "--head", "origin/main"], "nothing to check"),
])
def test_a_run_that_names_nothing_to_check_is_a_usage_error(run_cli, git_repo, fake_gh, change, flags, said):
    change()
    code, out, err = check(run_cli, git_repo, *flags)
    assert code == 2 and said in out["error"] and fake_gh.calls(STATUS) == [], err


def test_head_goes_with_check_only_and_a_repo_without_a_github_origin_has_no_pull_requests(run_cli, git_repo, change):
    head = change()
    code, out, _ = run_cli("pr", "--repo", git_repo.path, "--json", "--head", head, env=ACTOR)
    assert code == 2 and "--check" in json.loads(out)["error"]
    git_repo.git("remote", "set-url", "origin", "/somewhere/local")
    code, out, _ = run_cli("pr", "--check", "--repo", git_repo.path, "--json", env=ACTOR)
    assert code == 2 and "GitHub" in json.loads(out)["error"]

