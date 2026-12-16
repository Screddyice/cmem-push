"""End to end: the real CLI in a subprocess, against throwaway git repos and the fake gh."""
import json
import os
import stat

import pytest

from cmem_push import ledger


def signed_in(fake_gh):
    fake_gh.rule(r"^--version$", "gh version 2.99.0 (fake)\n")
    fake_gh.rule(r"^auth status$", stderr="Logged in to github.com account octo\n")


def checks(out):
    return {check["name"]: check for check in json.loads(out)["checks"]}


def test_doctor_passes_with_git_and_gh_and_lists_the_optional_tools(run_cli, fake_gh, git_repo):
    signed_in(fake_gh)
    code, out, err = run_cli("doctor", "--repo", git_repo.path, "--json")
    found = checks(out)
    assert code == 0, err
    assert json.loads(out)["ok"] is True and json.loads(out)["repo"] == "acme/widget"
    assert found["git"]["ok"] and found["gh"]["ok"] and found["gh auth"]["ok"]
    assert {"devin", "jev", "jury module", "jury python"} <= set(found)
    assert not found["devin"]["ok"] and not found["devin"]["required"]
    assert "gh auth" in err and "missing" in err and "MISSING" not in err
    assert found["git"]["detail"].startswith("git version")
    assert found["gh auth"]["detail"] == "Logged in to github.com account octo"  # gh says this on stderr


def test_doctor_finds_optional_tools_through_the_overrides(run_cli, fake_gh, sandbox):
    signed_in(fake_gh)
    tool = sandbox / "tool"
    tool.write_text("#!/bin/sh\n")
    tool.chmod(0o755)
    env = {"CMEM_PUSH_DEVIN": str(tool), "CMEM_PUSH_JEV": str(tool), "CMEM_PUSH_JURY_MODULE": str(tool),
           "CMEM_PUSH_JURY_PYTHON": str(tool)}
    code, out, _ = run_cli("doctor", "--json", env=env)
    assert code == 0 and all(check["ok"] for check in json.loads(out)["checks"])
    assert json.loads(out)["repo"] is None


def test_doctor_wants_tools_it_can_run_and_a_jury_module_it_can_read(run_cli, fake_gh, sandbox):
    signed_in(fake_gh)
    plain = sandbox / "plain-file"
    plain.write_text("not executable\n")
    env = {"CMEM_PUSH_DEVIN": str(plain), "CMEM_PUSH_JEV": str(sandbox), "CMEM_PUSH_JURY_MODULE": str(plain),
           "CMEM_PUSH_JURY_PYTHON": str(plain)}
    code, out, _ = run_cli("doctor", "--json", env=env)
    found = checks(out)
    assert code == 0  # none of these is required
    assert not found["devin"]["ok"] and not found["jury python"]["ok"], "a file that cannot be run is no tool"
    assert not found["jev"]["ok"], "a folder is no launcher"
    assert found["jury module"]["ok"], "the module is read, not run"
    code, out, _ = run_cli("doctor", "--json", env={**env, "CMEM_PUSH_JURY_MODULE": str(sandbox)})
    assert not checks(out)["jury module"]["ok"]


def test_doctor_exits_3_when_gh_is_missing(run_cli, sandbox):
    code, out, err = run_cli("doctor", "--json", env={"CMEM_PUSH_GH": str(sandbox / "no-gh")})
    assert code == 3
    assert json.loads(out)["ok"] is False and not checks(out)["gh"]["ok"]
    assert "MISSING  gh " in err  # a required tool is shouted, an optional one is not


def test_doctor_exits_3_when_gh_is_not_signed_in(run_cli, fake_gh):
    fake_gh.rule(r"^--version$", "gh version 2.99.0 (fake)\n")
    fake_gh.rule(r"^auth status$", stderr="You are not logged into any GitHub hosts.\n", code=1)
    code, out, _ = run_cli("doctor", "--json")
    assert code == 3 and checks(out)["gh"]["ok"] and not checks(out)["gh auth"]["ok"]


def test_doctor_exits_3_when_git_is_missing(run_cli, fake_gh, sandbox):
    signed_in(fake_gh)
    code, out, _ = run_cli("doctor", "--json", cwd=sandbox, env={"PATH": str(sandbox / "empty-bin")})
    assert code == 3 and not checks(out)["git"]["ok"]


def test_status_outside_a_git_repo_is_exit_2_with_valid_json(run_cli, tmp_path):
    code, out, err = run_cli("status", "--repo", tmp_path, "--json")
    assert code == 2
    assert json.loads(out)["ok"] is False and "not a git repository" in json.loads(out)["error"]
    assert "not a git repository" in err


def test_unknown_command_is_exit_2(run_cli):
    code, out, err = run_cli("frobnicate")
    assert code == 2 and out == "" and "frobnicate" in err


def test_invalid_config_json_is_exit_2_naming_the_file(run_cli, git_repo):
    (git_repo.path / ".cmem-push.json").write_text("{not json")
    code, out, err = run_cli("status", "--json", cwd=git_repo.path)
    assert code == 2 and ".cmem-push.json" in err
    assert ".cmem-push.json" in json.loads(out)["error"]


def test_status_without_an_origin_remote_uses_the_path(run_cli, git_repo):
    git_repo.git("remote", "remove", "origin")
    code, out, err = run_cli("status", "--json", cwd=git_repo.path)
    assert code == 0, err
    assert json.loads(out)["repo"] == str(git_repo.path)
    assert ledger.last("status")["repo"] == str(git_repo.path)


def test_status_on_a_detached_head_records_no_branch(run_cli, git_repo):
    git_repo.git("checkout", "-q", "--detach")
    code, _, err = run_cli("status", cwd=git_repo.path)
    assert code == 0, err
    row = ledger.last("status")
    assert row["branch"] == "" and row["sha"] == git_repo.git("rev-parse", "HEAD")


def test_status_reports_runs_pr_timings_and_last_stage_and_promote(run_cli, git_repo):
    for sha, ms, outcome in (("a1", 1000, "ok"), ("a2", 3000, "failed"), ("a3", 8000, "ok")):
        ledger.record_run("pr", "acme/widget", "feat", sha, "2026-01-01T00:00:00+00:00", ms, outcome)
    ledger.record_run("stage", "acme/widget", "staging", "s1", "2026-01-02T00:00:00+00:00", 40, "ok")
    ledger.record_run("promote", "acme/widget", "staging", "p1", "2026-01-03T00:00:00+00:00", 90, "blocked")
    ledger.record_run("pr", "acme/elsewhere", "feat", "zz", "2026-01-04T00:00:00+00:00", 99999, "ok")
    ledger.record_run("stage", "acme/elsewhere", "staging", "zs", "2026-01-05T00:00:00+00:00", 1, "ok")
    ledger.record_run("promote", "acme/elsewhere", "staging", "zp", "2026-01-05T00:00:00+00:00", 1, "ok")
    code, out, _ = run_cli("status", "--json", cwd=git_repo.path)
    data = json.loads(out)
    assert code == 0 and data["repo"] == "acme/widget" and data["channel"] == "dev"
    assert [run["sha"] for run in data["runs"]] == ["p1", "s1", "a3", "a2", "a1"]
    # a2 failed, so it opened no PR and does not count towards how long opening one takes
    assert data["pr"] == {"count": 2, "last_ms": 8000, "median_ms": 4500}
    assert data["last_stage"]["sha"] == "s1" and data["last_promote"]["outcome"] == "blocked"
    code, text, _ = run_cli("status", cwd=git_repo.path)
    assert code == 0 and "PRs opened: 2, last 8.0s, median 4.5s" in text and "promote" in text
    assert "status" in text


def test_status_with_an_empty_ledger(run_cli, git_repo):
    code, out, _ = run_cli("status", "--json", cwd=git_repo.path)
    data = json.loads(out)
    assert code == 0 and data["runs"] == [] and data["pr"] == {"count": 0, "last_ms": None, "median_ms": None}
    assert data["last_stage"] is None and data["last_promote"] is None


def test_the_ledger_is_migrated_once_and_reused_across_runs(run_cli, git_repo):
    for _ in range(2):
        assert run_cli("status", cwd=git_repo.path)[0] == 0
    assert ledger.migrate() == []
    assert [run["command"] for run in ledger.recent_runs()] == ["status", "status"]


def test_an_unwritable_ledger_directory_does_not_mask_the_result(run_cli, fake_gh, sandbox):
    if os.geteuid() == 0:
        pytest.skip("root can write anywhere, so this proves nothing as root")
    signed_in(fake_gh)
    locked = sandbox / "locked"
    locked.mkdir()
    locked.chmod(stat.S_IRUSR | stat.S_IXUSR)
    try:
        env = {"CMEM_PUSH_HOME": str(locked / "state")}
        code, out, err = run_cli("doctor", "--json", env=env)
        assert code == 0 and json.loads(out)["ok"] is True
        assert "ledger" in err
        code, out, err = run_cli("doctor", "--json", env={**env, "CMEM_PUSH_GH": str(sandbox / "no-gh")})
        assert code == 3 and json.loads(out)["ok"] is False and "ledger" in err
    finally:
        locked.chmod(stat.S_IRWXU)


def test_status_is_blocked_when_the_ledger_cannot_be_read(run_cli, git_repo, sandbox):
    blocker = sandbox / "a-file"
    blocker.write_text("")
    code, out, err = run_cli("status", "--json", cwd=git_repo.path, env={"CMEM_PUSH_HOME": str(blocker)})
    assert code == 3 and json.loads(out)["ok"] is False
    assert "cannot open the ledger" in json.loads(out)["error"] and "Traceback" not in err



def test_doctor_says_a_jury_module_it_may_not_read_is_missing(run_cli, fake_gh, sandbox):
    locked = sandbox / "locked.py"
    locked.write_text("x = 1\n")
    locked.chmod(0)
    if os.access(locked, os.R_OK):
        pytest.skip("this user can read any file")
    code, out, _ = run_cli("doctor", "--json", env={"CMEM_PUSH_JURY_MODULE": str(locked)})
    found = {c["name"]: c for c in json.loads(out)["checks"]}
    assert not found["jury module"]["ok"]
