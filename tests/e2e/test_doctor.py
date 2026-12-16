"""End to end: doctor, run as the real CLI in a subprocess against the fake gh."""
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


def test_unknown_command_is_exit_2(run_cli):
    code, out, err = run_cli("frobnicate")
    assert code == 2 and out == "" and "frobnicate" in err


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


def test_doctor_says_a_jury_module_it_may_not_read_is_missing(run_cli, fake_gh, sandbox):
    locked = sandbox / "locked.py"
    locked.write_text("x = 1\n")
    locked.chmod(0)
    if os.access(locked, os.R_OK):
        pytest.skip("this user can read any file")
    code, out, _ = run_cli("doctor", "--json", env={"CMEM_PUSH_JURY_MODULE": str(locked)})
    found = {c["name"]: c for c in json.loads(out)["checks"]}
    assert not found["jury module"]["ok"]
