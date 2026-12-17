"""install --schedule and --unschedule: the hourly review of one repo, on this user's own timer."""
import json

import pytest

from cmem_push import cli, ledger
from fakes.install_fakes import only_sandbox_agents, tool_repo  # noqa: F401
from fakes.timer_fakes import timers  # noqa: F401

LABEL = "cmem-push.review.acme.widget"


def install(capsys, *args):
    capsys.readouterr()
    code = cli.main(["install", *map(str, args), "--json"])
    return code, json.loads(capsys.readouterr().out)


def allow(fake_gh, role="admin"):
    fake_gh.rule(r"^api user$", {"login": "octo"})
    fake_gh.rule(r"repos/acme/widget/collaborators/octo/permission", {"permission": role, "role_name": role})


@pytest.fixture
def here(git_repo, fake_gh):
    """A repo its owner may write to, as --repo takes it."""
    allow(fake_gh)
    return git_repo.path


@pytest.fixture
def agent(sandbox):
    return sandbox / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def test_schedule_turns_it_on_and_unschedule_turns_it_off(here, sandbox, agent, timers, capsys):
    code, out = install(capsys, "--schedule", "--repo", here)
    assert code == 0 and out["schedule"]["on"] is True and out["schedule"]["label"] == LABEL, out
    assert timers.loaded() == [LABEL] and agent.is_file()
    assert not (sandbox / ".cmem-push" / "channels").exists(), "it installs no channel"
    assert ledger.last("install")["detail"]["schedule"] == "on"
    assert cli.main(["install", "--schedule", "--dry-run", "--repo", str(here)]) == 0
    assert "is already on" in capsys.readouterr().out, "which is how to see whether it is"
    code, out = install(capsys, "--unschedule", "--dry-run", "--repo", here)
    assert code == 0 and out["schedule"]["on"] is True and timers.loaded() == [LABEL]
    code, out = install(capsys, "--unschedule", "--repo", here)
    assert code == 0 and out["schedule"]["on"] is False and timers.loaded() == [] and not agent.exists()
    code, out = install(capsys, "--unschedule", "--repo", here)
    assert code == 0 and out["actions"] == []


def test_a_dry_run_prints_the_file_and_changes_nothing(here, sandbox, agent, timers, capsys):
    assert cli.main(["install", "--schedule", "--dry-run", "--repo", str(here)]) == 0
    said = capsys.readouterr().out
    assert "is not on yet" in said and "would write" in said and "cmem_push.hourly" in said and str(agent) in said
    assert not agent.parent.exists() and timers.loaded() == []
    assert not (sandbox / ".cmem-push" / "install.json").exists() and not (sandbox / ".cmem-push" / "schedule").exists()


def test_the_private_words_are_in_the_file_and_in_no_output(here, agent, timers, capsys, monkeypatch):
    monkeypatch.setenv("CMEM_PUSH_LESSONS_MEM", "mem-server")
    monkeypatch.setenv("CMEM_PUSH_LESSONS_PRIVATE", "Orchard Nine")
    said = []
    for more in (["--dry-run"], ["--dry-run", "--json"], ["--json"], []):
        assert cli.main(["install", "--schedule", "--repo", str(here), *more]) == 0
        said += capsys.readouterr()
    assert "Orchard Nine" in agent.read_text() and "Orchard" not in "".join(said)
    assert "Orchard" not in json.dumps(ledger.last("install")["detail"])
    assert said[0].count("run --schedule again") == 1 and "mem-server" in said[0]


def test_a_load_that_fails_is_blocked_and_recorded(here, agent, timers, capsys):
    timers.fail("bootstrap", "5: Input/output error")
    code, out = install(capsys, "--schedule", "--repo", here)
    assert code == 3 and "Input/output error" in out["error"] and not agent.exists()
    assert ledger.last("install")["outcome"] == "blocked"


def test_a_system_without_a_timer_is_blocked_and_says_so(here, sandbox, timers, capsys):
    timers.on("win32")
    for flag in ("--schedule", "--unschedule"):
        code, out = install(capsys, flag, "--repo", here)
        assert code == 3 and "win32" in out["error"] and "macOS" in out["error"] and "Linux" in out["error"]
    assert timers.calls() == [] and not (sandbox / ".cmem-push" / "schedule").exists()


def test_without_write_access_there_is_no_schedule(git_repo, agent, timers, capsys, fake_gh):
    allow(fake_gh, "read")
    code, out = install(capsys, "--schedule", "--repo", git_repo.path)
    assert code == 3 and "write permission" in out["error"] and not agent.exists()


def test_wrong_ways_to_ask(here, tmp_path, timers, capsys):
    for args in (["--schedule", "--repo", tmp_path], ["--schedule", "--repo", here, "--channel", "staging"],
                 ["--unschedule", "--repo", here, "--source", "x"], ["--schedule", "--unschedule", "--repo", here],
                 ["--schedule", "--uninstall", "--repo", here]):
        code, out = install(capsys, *args)
        assert code == 2, args
        assert args[2] != tmp_path or "GitHub origin" in out["error"]
    assert timers.calls() == []


def test_a_plain_install_never_schedules_and_uninstall_turns_the_channels_schedule_off(
        tool_repo, fake_gh, agent, timers, capsys, monkeypatch):
    allow(fake_gh)
    install(capsys, "--channel", "staging", "--source", tool_repo.url)
    assert timers.calls() == [] and not agent.exists()
    monkeypatch.setenv("CMEM_PUSH_CHANNEL", "staging")  # as the installed launcher runs it
    assert install(capsys, "--schedule", "--repo", tool_repo.path)[0] == 0
    code, out = install(capsys, "--channel", "staging", "--uninstall", "--dry-run")
    assert code == 0 and timers.loaded() == [LABEL]
    code, out = install(capsys, "--channel", "staging", "--uninstall")
    assert code == 0 and timers.loaded() == [] and not agent.exists()
