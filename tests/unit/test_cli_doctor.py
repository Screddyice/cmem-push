"""CLI behaviour that needs a real command to show: doctor."""
import json

from cmem_push import cli, commands, ledger


def test_doctor_still_runs_and_reports_a_command_file_that_cannot_be_imported(broken_command, capsys):
    assert cli.main(["doctor", "--json"]) == 3
    out, err = capsys.readouterr()
    check = next(c for c in json.loads(out)["checks"] if c["name"] == "command broken")
    assert check["required"] and not check["ok"] and "a_module_that_is_not_installed" in check["detail"]
    assert "broken.py" in err


def test_a_repo_path_that_does_not_exist_is_exit_2_for_every_command(hello, tmp_path, capsys):
    """A command that runs without a repo must still not pass on a mistyped --repo."""
    hello(needs_repo=False)
    assert cli.main(["hello", "--repo", str(tmp_path / "typo"), "--json"]) == 2
    out, err = capsys.readouterr()
    assert "no such directory" in json.loads(out)["error"] and "hello there" not in err
    assert cli.main(["doctor", "--repo", str(tmp_path / "typo")]) == 2


def test_doctor_reports_a_tool_that_hangs_instead_of_hanging_with_it(tmp_path, monkeypatch, capsys):
    from cmem_push.commands import doctor
    stuck = tmp_path / "stuck-gh"
    stuck.write_text("#!/bin/sh\nsleep 30\n")
    stuck.chmod(0o755)
    monkeypatch.setenv("CMEM_PUSH_GH", str(stuck))
    monkeypatch.setattr(doctor, "TIMEOUT", 0.3)
    assert cli.main(["doctor", "--json"]) == 3
    found = {check["name"]: check for check in json.loads(capsys.readouterr().out)["checks"]}
    assert found["git"]["ok"] and not found["gh"]["ok"] and "timed out" in found["gh"]["detail"]


def test_a_usage_error_on_a_known_command_is_recorded_under_that_command(capsys):
    assert cli.main(["doctor", "--no-such-flag"]) == 2
    row = ledger.last("doctor")
    assert row["outcome"] == "failed" and row["detail"]["error"] == "usage error"


def test_asking_for_help_is_not_recorded_as_a_failed_run(capsys):
    assert cli.main(["--help"]) == 0
    assert cli.main(["doctor", "--help"]) == 0
    assert ledger.last("(usage)") is None and ledger.last("doctor") is None


def test_a_usage_error_names_the_command_in_json_as_it_does_in_the_ledger(capsys):
    assert cli.main(["doctor", "--no-such-flag", "--json"]) == 2
    assert json.loads(capsys.readouterr().out)["command"] == "doctor"
