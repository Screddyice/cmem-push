"""schedule.py: the files of the hourly review, and loading them. The timer tools are fakes."""
import configparser
import os
import plistlib
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from cmem_push import CmemError, hourly, installed, lessons, proc, schedule
from fakes.hourly_fakes import tool  # noqa: F401
from fakes.install_fakes import only_sandbox_agents  # noqa: F401
from fakes.timer_fakes import timers  # noqa: F401

SLUG, LABEL = "acme/widget", "cmem-push.review.acme.widget"
both = pytest.mark.parametrize("system", ("darwin", "linux"))


def on(git_repo, dry=False):
    return schedule.on(installed.Made(), git_repo.path, SLUG, dry)


def off(dry=False):
    return schedule.off(installed.Made(), SLUG, dry)


def files(sandbox, system="darwin"):
    if system == "darwin":
        return [sandbox / "Library" / "LaunchAgents" / f"{LABEL}.plist"]
    return [sandbox / ".config" / "systemd" / "user" / f"{LABEL}.{kind}" for kind in ("service", "timer")]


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


def test_on_linux_it_is_a_user_timer_and_a_service(git_repo, sandbox, timers):
    timers.on("linux")
    state = on(git_repo)
    service, timer = (path.read_text() for path in files(sandbox, "linux"))
    assert "OnCalendar=hourly" in timer and "WantedBy=timers.target" in timer
    assert "Type=oneshot" in service and "KillMode=mixed" in service and "SuccessExitStatus=1" in service
    assert f"StandardOutput=append:{hourly.log_file(SLUG)}" in service
    assert timers.loaded() == [f"{LABEL}.timer"] and ["--user", "daemon-reload"] in timers.calls()
    assert "enable-linger" in " ".join(state.notes)


@both
def test_the_system_can_start_what_was_written(system, git_repo, tool, sandbox, timers, fake_gh, monkeypatch):
    """Run it the way the system does: these arguments, this environment and nothing else from the shell."""
    timers.on(system)
    fake_gh.rule(r"^api user$", {"login": "octo"})
    fake_gh.rule(r"repos/acme/widget/collaborators/octo/permission", {"permission": "admin", "role_name": "admin"})
    fake_gh.rule(r"^pr list", [])
    monkeypatch.setattr(schedule, "SOURCE", tool.folder / "src")
    monkeypatch.setenv("CMEM_PUSH_JEV", "/odd path/100% \"jev\" $HOME\\x")
    on(git_repo)
    if system == "darwin":
        cmd, env = plist(sandbox)["ProgramArguments"], plist(sandbox)["EnvironmentVariables"]
    else:
        text = files(sandbox, "linux")[0].read_text()
        cmd = [word.replace("%%", "%").replace("$$", "$") for word in shlex.split(re.search("^ExecStart=(.*)$", text, re.M)[1])]
        env = dict(shlex.split(line)[0].replace("%%", "%").split("=", 1) for line in re.findall("^Environment=(.*)$", text, re.M))
        configparser.ConfigParser(strict=False, interpolation=None).read_string(text)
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


def lessons_set(monkeypatch, **values):
    for name in ("CORPUS", "MEM", "PRIVATE"):
        monkeypatch.delenv(f"CMEM_PUSH_LESSONS_{name}", raising=False)
    for name, value in values.items():
        monkeypatch.setenv(f"CMEM_PUSH_LESSONS_{name}", value)


def carried(sandbox, system) -> str:
    """The file that holds the settings, as the system reads it."""
    return files(sandbox, system)[0].read_text()


@both
def test_a_lessons_source_goes_along_with_the_private_words_and_only_this_user_can_read_them(
        system, git_repo, sandbox, timers, monkeypatch):
    timers.on(system)
    lessons_set(monkeypatch, CORPUS="corpus-server --stdio", MEM="mem-server", PRIVATE="Orchard Nine, AB 12")
    umask = os.umask(0)
    try:
        state = on(git_repo)
    finally:
        os.umask(umask)
    text = carried(sandbox, system)
    assert all(value in text for value in ("corpus-server --stdio", "mem-server", "Orchard Nine, AB 12"))
    assert all(path.stat().st_mode & 0o077 == 0 for path in files(sandbox, system))
    assert "Orchard" not in str(state) and "CMEM_PUSH_LESSONS_PRIVATE" in str(state.files), "said to be there, not shown"
    assert "Orchard" not in str(on(git_repo, dry=True))


@both
def test_private_words_that_change_after_the_schedule_are_said_to_be_old_until_it_is_set_again(
        system, git_repo, sandbox, timers, monkeypatch):
    timers.on(system)
    lessons_set(monkeypatch, MEM="mem-server")
    assert "holds no private words" in " ".join(on(git_repo).notes)
    lessons_set(monkeypatch, MEM="mem-server", PRIVATE="Orchard Nine")
    state = on(git_repo, dry=True)
    assert state.changed and "Orchard" not in carried(sandbox, system), "the schedule still runs without the new words"
    assert "run --schedule again" in " ".join(state.notes)
    assert on(git_repo).changed and "Orchard Nine" in carried(sandbox, system)
    lessons_set(monkeypatch, MEM="mem-server", PRIVATE="Orchard Nine, Tern")
    assert on(git_repo, dry=True).changed and on(git_repo).changed and "Tern" in carried(sandbox, system)


def test_private_words_are_not_written_where_no_source_needs_them(git_repo, sandbox, timers, monkeypatch):
    lessons_set(monkeypatch, PRIVATE="Orchard Nine")
    state = on(git_repo)
    assert "LESSONS" not in carried(sandbox, "darwin") and "private words" not in " ".join(state.notes)


def test_the_schedule_carries_every_lessons_setting_that_lessons_reads():
    read = set(re.findall(r"CMEM_PUSH_LESSONS_[A-Z_]+", Path(lessons.__file__).read_text()))
    assert {lessons.CORPUS, lessons.MEM, lessons.PRIVATE} == read
    assert {name for name in schedule.CARRIED if "LESSONS" in name} == read


def test_a_lessons_command_that_holds_a_secret_is_not_written(git_repo, sandbox, timers, monkeypatch):
    lessons_set(monkeypatch, MEM="mem-server --key gh" + "p_" + "a" * 36)
    with pytest.raises(CmemError, match="CMEM_PUSH_LESSONS_MEM") as stop:
        on(git_repo)
    assert stop.value.exit_code == 2 and "aaaa" not in str(stop.value) and not files(sandbox)[0].exists()


def test_a_setting_with_a_line_break_is_refused(git_repo, sandbox, timers, monkeypatch):
    monkeypatch.setenv("CMEM_PUSH_JEV", "jev\nEnvironment=LD_PRELOAD=x")
    with pytest.raises(CmemError) as stop:
        on(git_repo)
    assert stop.value.exit_code == 2 and "CMEM_PUSH_JEV" in str(stop.value) and timers.calls() == []


@both
def test_the_same_again_changes_nothing_and_a_new_setting_replaces_it(system, git_repo, sandbox, timers, monkeypatch):
    timers.on(system)
    on(git_repo)
    before = len(timers.calls())
    state = on(git_repo)
    assert state.on and state.changed == [] and len(timers.calls()) == before + 1, "it only looked"
    monkeypatch.setenv("CMEM_PUSH_ACTOR", "octo")
    state = on(git_repo, dry=True)
    assert state.on and state.changed and "CMEM_PUSH_ACTOR" not in files(sandbox, system)[0].read_text()
    assert on(git_repo).changed and len(timers.loaded()) == 1
    assert "CMEM_PUSH_ACTOR" in files(sandbox, system)[0].read_text()


@both
def test_a_load_that_fails_leaves_nothing_half_installed(system, git_repo, sandbox, timers):
    timers.on(system)
    timers.fail("bootstrap" if system == "darwin" else "enable", "5: Input/output error")
    with pytest.raises(CmemError, match="Input/output error.*is off") as stop:
        on(git_repo)
    assert stop.value.exit_code == 3 and timers.loaded() == []
    assert not any(path.exists() for path in files(sandbox, system)) and installed.Made().entries == {}


def test_a_system_without_a_timer_is_blocked(git_repo, timers):
    timers.on("win32")
    for change in (lambda: on(git_repo), off):
        with pytest.raises(CmemError, match="win32.*macOS.*Linux"):
            change()
    assert timers.calls() == []


def test_no_timer_tool_is_blocked(git_repo, sandbox, timers, monkeypatch):
    monkeypatch.setenv("CMEM_PUSH_LAUNCHCTL", "/no/such/launchctl")
    with pytest.raises(CmemError, match="/no/such/launchctl"):
        on(git_repo)
    assert not files(sandbox)[0].exists()


@both
def test_off_stops_it_and_removes_the_files(system, git_repo, sandbox, timers):
    timers.on(system)
    on(git_repo)
    assert off(dry=True).on and files(sandbox, system)[0].exists() and timers.loaded()
    state = off()
    assert not state.on and state.changed == [str(path) for path in files(sandbox, system)] and timers.loaded() == []
    assert not any(path.exists() for path in files(sandbox, system)) and installed.Made().entries == {}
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


@both
@pytest.mark.parametrize("trouble", ("an answer it does not know", "no timer tool"))
def test_when_it_cannot_tell_whether_it_is_on_nothing_is_removed(system, trouble, git_repo, sandbox, timers, monkeypatch):
    timers.on(system)
    on(git_repo)
    if trouble == "no timer tool":
        monkeypatch.setenv("CMEM_PUSH_LAUNCHCTL" if system == "darwin" else "CMEM_PUSH_SYSTEMCTL", "/no/such/tool")
    else:
        timers.fail("print" if system == "darwin" else "is-active", "Failed to connect to bus")
    for change in (lambda: on(git_repo), off):
        with pytest.raises(CmemError) as stop:
            change()
        assert stop.value.exit_code == 3 and files(sandbox, system)[0].exists()
        assert str(files(sandbox, system)[0]) in installed.Made().entries


def test_one_that_will_not_stop_is_kept_and_said(git_repo, sandbox, timers):
    on(git_repo)
    timers.fail("bootout", "not permitted")
    with pytest.raises(CmemError, match="not permitted"):
        off()
    assert files(sandbox)[0].exists() and timers.loaded() == [LABEL]


@pytest.mark.parametrize("change", ("off", "a new setting"))
def test_on_linux_a_run_that_cannot_be_stopped_is_said_and_the_files_stay(change, git_repo, sandbox, timers, monkeypatch):
    timers.on("linux")
    on(git_repo)
    was = [path.read_text() for path in files(sandbox, "linux")]
    timers.fail("stop", "Job for the service failed")
    if change != "off":
        monkeypatch.setenv("CMEM_PUSH_ACTOR", "octo")
    with pytest.raises(CmemError, match="run.*could not be stopped.*Job for the service failed") as stop:
        off() if change == "off" else on(git_repo)
    assert stop.value.exit_code == 3 and [path.read_text() for path in files(sandbox, "linux")] == was
    assert str(files(sandbox, "linux")[0]) in installed.Made().entries
    with pytest.raises(CmemError, match="could not be stopped"):
        off()  # the timer is off by now, and the run still goes on: asked again, it still says so
    assert all(path.exists() for path in files(sandbox, "linux"))
    timers.fail("stop")
    assert not off().on and not any(path.exists() for path in files(sandbox, "linux"))


def test_on_linux_a_service_that_is_not_loaded_counts_as_stopped(git_repo, sandbox, timers, monkeypatch):
    timers.on("linux")
    on(git_repo)
    real = schedule._tool
    monkeypatch.setattr(schedule, "_tool", lambda *args: proc.Result(5, "", "Unit not loaded.") if args[0] == "stop"
                        else real(*args))
    assert not off().on and not any(path.exists() for path in files(sandbox, "linux"))


def test_the_timer_tool_is_the_real_one_unless_it_is_named(timers, monkeypatch):
    seen = []
    monkeypatch.setattr(proc, "run", lambda cmd, **more: seen.append(cmd) or proc.Result(0, "", ""))
    for name, system, binary in (("CMEM_PUSH_LAUNCHCTL", "darwin", "launchctl"), ("CMEM_PUSH_SYSTEMCTL", "linux", "systemctl")):
        timers.on(system)
        monkeypatch.delenv(name)
        assert schedule.loaded(SLUG) is True and Path(seen[-1][0]).name == binary
