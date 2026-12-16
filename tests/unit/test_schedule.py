"""schedule.py: the files of the hourly review, and loading them. The timer tools are fakes."""
import os
import plistlib
import re
import subprocess
import sys
from pathlib import Path

import pytest

from cmem_push import CmemError, hourly, installed, proc, schedule
from fakes.hourly_fakes import tool  # noqa: F401
from fakes.install_fakes import only_sandbox_agents  # noqa: F401
from fakes.timer_fakes import timers  # noqa: F401

SLUG, LABEL = "acme/widget", "cmem-push.review.acme.widget"


def on(git_repo, dry=False):
    return schedule.on(installed.Made(), git_repo.path, SLUG, dry)


def off(dry=False):
    return schedule.off(installed.Made(), SLUG, dry)


def files(sandbox):
    return [sandbox / "Library" / "LaunchAgents" / f"{LABEL}.plist"]


def plist(sandbox) -> dict:
    return plistlib.loads(files(sandbox)[0].read_bytes())


def test_it_is_one_hourly_agent_named_after_the_repo(git_repo, sandbox, timers):
    state = on(git_repo)
    agent, log = plist(sandbox), sandbox / ".cmem-push" / "schedule" / f"{LABEL}.log"
    assert state.on and state.changed == [str(files(sandbox)[0])]
    assert agent["Label"] == LABEL and agent["StartInterval"] == 3600 and not agent.get("RunAtLoad")
    assert agent["StandardOutPath"] == agent["StandardErrorPath"] == str(log) and log.parent.is_dir()
    assert agent["ExitTimeOut"] > hourly.GRACE, "the run gets to stop its models before it is killed"
    assert agent["ProgramArguments"] == [sys.executable, "-P", "-m", "cmem_push.hourly", "--repo", str(git_repo.path),
                                         "--slug", SLUG]
    assert timers.loaded() == [LABEL] and ["bootstrap", f"gui/{os.getuid()}", str(files(sandbox)[0])] in timers.calls()


def test_the_system_can_start_what_was_written(git_repo, tool, sandbox, timers, fake_gh, monkeypatch):
    """Run it the way the system does: these arguments, this environment and nothing else from the shell."""
    fake_gh.rule(r"^api user$", {"login": "octo"})
    fake_gh.rule(r"repos/acme/widget/collaborators/octo/permission", {"permission": "admin", "role_name": "admin"})
    fake_gh.rule(r"^pr list", [])
    monkeypatch.setattr(schedule, "SOURCE", tool.folder / "src")
    monkeypatch.setenv("CMEM_PUSH_JEV", "/odd path/100% \"jev\" $HOME\\x")
    on(git_repo)
    cmd, env = plist(sandbox)["ProgramArguments"], plist(sandbox)["EnvironmentVariables"]
    assert env["CMEM_PUSH_JEV"] == "/odd path/100% \"jev\" $HOME\\x"
    ran = subprocess.run(cmd, env={**env, "HOME": str(sandbox), "CMEM_PUSH_FAKE_GH_STATE": os.environ["CMEM_PUSH_FAKE_GH_STATE"]},
                         cwd="/", capture_output=True, text=True, timeout=120)
    assert tool.ran() == [["review", "--all", "--repo", str(git_repo.path), "--json"]], ran.stdout + ran.stderr


def test_the_environment_is_written_out_because_the_timer_has_none(git_repo, sandbox, timers, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(sandbox / "agent"))
    monkeypatch.setenv("CMEM_PUSH_TOKEN", "not-for-a-file")
    monkeypatch.setenv("GH_TOKEN", "nor-this")
    state = on(git_repo)
    env = plist(sandbox)["EnvironmentVariables"]
    assert env["PATH"] == os.environ["PATH"] and env["CMEM_PUSH_GH"] == os.environ["CMEM_PUSH_GH"]
    assert env["CMEM_PUSH_HOME"] == str(sandbox / ".cmem-push") and env["CMEM_PUSH_CHANNEL"] == "dev"
    assert env["CLAUDE_CONFIG_DIR"] == str(sandbox / "agent") and "CODEX_HOME" not in env
    assert env["PYTHONDONTWRITEBYTECODE"] == "1", "an hourly run must not write python cache into the checkout"
    text = files(sandbox)[0].read_text() + str(state)
    assert "not-for-a-file" not in text and "nor-this" not in text
    assert "GH_TOKEN" in " ".join(state.notes), "a sign-in the timer will not have is said"
    assert files(sandbox)[0].stat().st_mode & 0o077 == 0


def test_a_setting_with_a_line_break_is_refused(git_repo, sandbox, timers, monkeypatch):
    monkeypatch.setenv("CMEM_PUSH_JEV", "jev\nEnvironment=LD_PRELOAD=x")
    with pytest.raises(CmemError) as stop:
        on(git_repo)
    assert stop.value.exit_code == 2 and "CMEM_PUSH_JEV" in str(stop.value) and timers.calls() == []


def test_the_same_again_changes_nothing_and_a_new_setting_replaces_it(git_repo, sandbox, timers, monkeypatch):
    on(git_repo)
    before = len(timers.calls())
    state = on(git_repo)
    assert state.on and state.changed == [] and len(timers.calls()) == before + 1, "it only looked"
    monkeypatch.setenv("CMEM_PUSH_ACTOR", "octo")
    state = on(git_repo, dry=True)
    assert state.on and state.changed and "CMEM_PUSH_ACTOR" not in files(sandbox)[0].read_text()
    assert on(git_repo).changed and len(timers.loaded()) == 1
    assert "CMEM_PUSH_ACTOR" in files(sandbox)[0].read_text()


def test_a_load_that_fails_leaves_nothing_half_installed(git_repo, sandbox, timers):
    timers.fail("bootstrap", "5: Input/output error")
    with pytest.raises(CmemError, match="Input/output error.*is off") as stop:
        on(git_repo)
    assert stop.value.exit_code == 3 and timers.loaded() == []
    assert not any(path.exists() for path in files(sandbox)) and installed.Made().entries == {}


def test_a_system_without_a_timer_is_blocked(git_repo, timers):
    timers.on("win32")
    for change in (lambda: on(git_repo), off):
        with pytest.raises(CmemError, match="win32.*macOS"):
            change()
    assert timers.calls() == []


def test_no_timer_tool_is_blocked(git_repo, sandbox, timers, monkeypatch):
    monkeypatch.setenv("CMEM_PUSH_LAUNCHCTL", "/no/such/launchctl")
    with pytest.raises(CmemError, match="/no/such/launchctl"):
        on(git_repo)
    assert not files(sandbox)[0].exists()


def test_off_stops_it_and_removes_the_files(git_repo, sandbox, timers):
    on(git_repo)
    assert off(dry=True).on and files(sandbox)[0].exists() and timers.loaded()
    state = off()
    assert not state.on and state.changed == [str(path) for path in files(sandbox)] and timers.loaded() == []
    assert not any(path.exists() for path in files(sandbox)) and installed.Made().entries == {}
    assert off().changed == []


@pytest.mark.parametrize("how", ("someone else's", "edited since"))
def test_a_file_this_tool_did_not_write_is_never_replaced_or_removed(how, git_repo, sandbox, timers):
    path = files(sandbox)[0]
    if how == "edited since":
        on(git_repo)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("mine\n")
    was = timers.loaded()
    for change in (lambda: on(git_repo), off):
        with pytest.raises(CmemError, match=re.escape(str(path))) as stop:
            change()
        assert stop.value.exit_code == 3 and path.read_text() == "mine\n" and timers.loaded() == was


@pytest.mark.parametrize("trouble", ("an answer it does not know", "no timer tool"))
def test_when_it_cannot_tell_whether_it_is_on_nothing_is_removed(trouble, git_repo, sandbox, timers, monkeypatch):
    on(git_repo)
    if trouble == "no timer tool":
        monkeypatch.setenv("CMEM_PUSH_LAUNCHCTL", "/no/such/launchctl")
    else:
        timers.fail("print", "Could not find domain for user")
    for change in (lambda: on(git_repo), off):
        with pytest.raises(CmemError) as stop:
            change()
        assert stop.value.exit_code == 3 and files(sandbox)[0].exists()
        assert str(files(sandbox)[0]) in installed.Made().entries


def test_one_that_will_not_stop_is_kept_and_said(git_repo, sandbox, timers):
    on(git_repo)
    timers.fail("bootout", "not permitted")
    with pytest.raises(CmemError, match="not permitted"):
        off()
    assert files(sandbox)[0].exists() and timers.loaded() == [LABEL]


def test_the_timer_tool_is_the_real_one_unless_it_is_named(timers, monkeypatch):
    seen = []
    monkeypatch.setattr(proc, "run", lambda cmd, **more: seen.append(cmd) or proc.Result(0, "", ""))
    monkeypatch.delenv("CMEM_PUSH_LAUNCHCTL")
    assert schedule.loaded(SLUG) is True and Path(seen[0][0]).name == "launchctl"
