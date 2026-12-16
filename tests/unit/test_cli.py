import json
import sys

import pytest

from cmem_push import CmemError, cli, commands, ledger


def test_unknown_command_and_no_command_are_exit_2(capsys):
    assert cli.main(["nope"]) == 2
    assert cli.main([]) == 2
    assert "usage" in capsys.readouterr().err.lower()


def test_usage_error_with_json_still_prints_json(capsys):
    assert cli.main(["nope", "--json"]) == 2
    assert json.loads(capsys.readouterr().out) == {"command": None, "ok": False, "exit_code": 2,
                                                   "error": "usage error"}


def test_a_new_command_file_is_discovered_with_the_shared_flags(hello, git_repo, capsys):
    hello()
    assert cli.main(["hello", "--repo", str(git_repo.path), "--json"]) == 0
    out, err = capsys.readouterr()
    assert json.loads(out) == {"repo": str(git_repo.path), "slug": "acme/widget", "branch": "main",
                               "base": "staging", "ok": True, "exit_code": 0}
    assert "hello there" in err
    assert cli.main(["hello", "--repo", str(git_repo.path)]) == 0
    assert capsys.readouterr().out == "hello there\n"


def test_every_run_records_one_ledger_row(hello, git_repo):
    hello()
    sha = git_repo.git("rev-parse", "HEAD")
    for code in (0, 1, 3):
        assert cli.main(["hello", "--repo", str(git_repo.path), "--code", str(code)]) == code
    runs = ledger.recent_runs()
    assert [r["outcome"] for r in runs] == ["blocked", "failed", "ok"]
    assert {(r["command"], r["repo"], r["branch"], r["sha"]) for r in runs} == {
        ("hello", "acme/widget", "main", sha)}
    assert runs[0]["detail"] == {"scheduled": False, "greeting": "hi"}
    assert runs[0]["duration_ms"] >= 0 and runs[0]["started_at"].endswith("+00:00")


@pytest.mark.parametrize("name,value,scheduled", [
    ("CMEM_PUSH_SCHEDULED", "1", True), ("GITHUB_EVENT_NAME", "schedule", True),
    ("CMEM_PUSH_SCHEDULED", "0", False), ("GITHUB_EVENT_NAME", "workflow_dispatch", False)])
def test_every_row_says_whether_a_schedule_started_the_run(hello, git_repo, monkeypatch, name, value, scheduled):
    hello()
    monkeypatch.setenv(name, value)
    assert cli.main(["hello", "--repo", str(git_repo.path)]) == 0
    assert ledger.last("hello")["detail"]["scheduled"] is scheduled
    assert cli.main(["hello", "--repo", str(git_repo.path), "--boom", "known"]) == 2
    assert ledger.last("hello")["detail"]["scheduled"] is scheduled, "also when the command fails"


def test_a_known_error_keeps_its_exit_code_and_is_recorded(hello, git_repo, capsys):
    hello()
    assert cli.main(["hello", "--repo", str(git_repo.path), "--boom", "known", "--json"]) == 2
    out, err = capsys.readouterr()
    assert json.loads(out) == {"command": "hello", "ok": False, "exit_code": 2, "error": "bad setting"}
    assert "bad setting" in err
    assert ledger.last("hello")["outcome"] == "failed"
    assert ledger.last("hello")["detail"] == {"scheduled": False, "error": "bad setting"}


def test_an_unexpected_error_is_blocked_not_a_pass(hello, git_repo, capsys):
    hello()
    assert cli.main(["hello", "--repo", str(git_repo.path), "--boom", "x", "--json"]) == 3
    out, err = capsys.readouterr()
    assert json.loads(out)["error"] == "RuntimeError: kaboom"
    assert "Traceback" in err
    assert ledger.last("hello")["outcome"] == "blocked"


def test_a_ledger_write_error_never_hides_the_result(hello, git_repo, capsys, monkeypatch):
    hello()

    def broken(*args, **kwargs):
        raise ledger.LedgerError("disk full")

    monkeypatch.setattr(ledger, "record_run", broken)
    assert cli.main(["hello", "--repo", str(git_repo.path), "--code", "1", "--json"]) == 1
    out, err = capsys.readouterr()
    assert json.loads(out)["branch"] == "main"
    assert "ledger" in err and "disk full" in err


def test_outside_a_git_repo_is_exit_2(hello, tmp_path, capsys):
    hello()
    assert cli.main(["hello", "--repo", str(tmp_path), "--json"]) == 2
    out, _ = capsys.readouterr()
    assert "not a git repository" in json.loads(out)["error"]
    assert ledger.last("hello")["repo"] == str(tmp_path)


def test_a_command_can_opt_out_of_needing_a_repo(hello, tmp_path, capsys):
    hello(needs_repo=False)
    assert cli.main(["hello", "--repo", str(tmp_path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"repo": "None", "slug": None, "branch": None, "base": None,
                                                   "ok": True, "exit_code": 0}


def test_an_unknown_channel_stops_the_command_before_it_runs(hello, git_repo, capsys, monkeypatch):
    hello()
    monkeypatch.setenv("CMEM_PUSH_CHANNEL", "prod")
    assert cli.main(["hello", "--repo", str(git_repo.path), "--json"]) == 2
    out, err = capsys.readouterr()
    assert json.loads(out)["ok"] is False and "unknown channel" in json.loads(out)["error"]
    assert "hello there" not in err


def test_a_command_file_that_cannot_be_imported_is_blocked_when_it_is_asked_for(broken_command, capsys):
    """It must not read as an unknown command (exit 2) or vanish from the list: it is there and cannot run."""
    assert cli.main(["broken", "--json"]) == 3
    out, err = capsys.readouterr()
    answer = json.loads(out)
    assert answer["exit_code"] == 3 and answer["ok"] is False
    assert "broken.py" in answer["error"] and "a_module_that_is_not_installed" in answer["error"]
    assert ledger.last("broken")["outcome"] == "blocked"


def test_another_command_runs_beside_a_broken_one_and_says_so(broken_command, hello, git_repo, capsys):
    hello()
    assert cli.main(["hello", "--repo", str(git_repo.path), "--json"]) == 0
    out, err = capsys.readouterr()
    assert json.loads(out)["repo"] == str(git_repo.path)
    assert "cannot load the command file broken.py" in err


def test_repo_expands_a_tilde_that_no_shell_expanded(hello, git_repo, sandbox, capsys):
    hello()
    (sandbox / "link").symlink_to(git_repo.path)
    assert cli.main(["hello", "--repo=~/link", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["repo"] == str(git_repo.path)


def test_cmem_error_defaults_to_blocked():
    assert CmemError("x").exit_code == 3 and CmemError("x", exit_code=2).exit_code == 2


def test_a_run_stopped_by_hand_is_recorded_as_blocked(hello, git_repo, capsys):
    hello()
    assert cli.main(["hello", "--repo", str(git_repo.path), "--boom", "stop", "--json"]) == 3
    out, err = capsys.readouterr()
    assert json.loads(out)["error"] == "interrupted" and "Traceback" not in err
    assert ledger.last("hello")["outcome"] == "blocked"


def test_a_failure_after_the_answer_was_printed_still_leaves_one_json_object(hello, git_repo, capsys):
    """--json promises one object on stdout. A second one would break whatever parses it."""
    hello()
    assert cli.main(["hello", "--repo", str(git_repo.path), "--boom", "late", "--json"]) == 3
    out, err = capsys.readouterr()
    answer = json.loads(out)  # one object, and it agrees with the exit code
    assert answer == {"command": "hello", "ok": False, "exit_code": 3,
                      "error": "failed after the answer was printed", "partial": {"where": str(git_repo.path)}}
    assert "failed after the answer was printed" in err
    assert ledger.last("hello")["outcome"] == "blocked"


def test_json_is_printed_once_at_the_end_even_when_a_command_emits_twice(tmp_path, monkeypatch, git_repo, capsys):
    extra = tmp_path / "twice_commands"
    extra.mkdir()
    (extra / "twice.py").write_text(
        "from cmem_push import cli\n"
        "def register(subparsers):\n"
        "    subparsers.add_parser('twice', help='emit twice').set_defaults(func=run)\n"
        "def run(args):\n"
        "    cli.emit(args, {'step': 1})\n"
        "    cli.emit(args, {'step': 2})\n"
        "    return 0\n")
    monkeypatch.setattr(commands, "__path__", [*commands.__path__, str(extra)])
    monkeypatch.delitem(sys.modules, "cmem_push.commands.twice", raising=False)
    assert cli.main(["twice", "--repo", str(git_repo.path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"step": 2, "ok": True, "exit_code": 0}


@pytest.mark.parametrize("code, ok", [(0, True), (1, False)])
def test_json_gets_one_object_even_when_the_command_printed_no_answer(hello, git_repo, capsys, code, ok):
    hello()
    assert cli.main(["hello", "--repo", str(git_repo.path), "--quiet", "--code", str(code), "--json"]) == code
    assert json.loads(capsys.readouterr().out) == {"command": "hello", "ok": ok, "exit_code": code}


def test_a_usage_error_with_no_known_command_is_recorded_without_what_was_typed(capsys):
    assert cli.main(["nope", "--token", "abc123"]) == 2
    row = ledger.last("(usage)")
    assert row["outcome"] == "failed"
    assert "abc123" not in json.dumps(row) and "nope" not in json.dumps(row)


@pytest.mark.parametrize("body", [
    "    subparsers.add_parser('bad', help='x')\n    raise RuntimeError('boom at register')\n",
    "    raise RuntimeError('boom at register')\n",
])
def test_a_command_whose_register_raises_stops_only_itself(tmp_path, monkeypatch, hello, git_repo, capsys, body):
    extra = tmp_path / "bad_commands"
    extra.mkdir()
    (extra / "bad.py").write_text("def register(subparsers):\n" + body)
    monkeypatch.setattr(commands, "__path__", [*commands.__path__, str(extra)])
    monkeypatch.delitem(sys.modules, "cmem_push.commands.bad", raising=False)
    hello()
    assert cli.main(["hello", "--repo", str(git_repo.path), "--json"]) == 0
    assert "bad.py" in capsys.readouterr().err
    assert cli.main(["bad", "--json"]) == 3
    answer = json.loads(capsys.readouterr().out)
    assert answer["exit_code"] == 3 and "boom at register" in answer["error"]
    assert ledger.last("bad")["outcome"] == "blocked"


def test_an_answer_always_carries_ok_and_the_exit_code(hello, git_repo, capsys):
    """A command that prints an answer and then returns 1 must not look like a success to whoever parses it."""
    hello()
    assert cli.main(["hello", "--repo", str(git_repo.path), "--boom", "claims-ok", "--code", "1", "--json"]) == 1
    assert json.loads(capsys.readouterr().out) == {"ok": False, "found": 3, "exit_code": 1}
    assert cli.main(["hello", "--repo", str(git_repo.path), "--boom", "claims-ok", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"ok": True, "found": 3, "exit_code": 0}


def test_a_command_that_calls_exit_is_still_recorded_and_answered(hello, git_repo, capsys):
    hello()
    assert cli.main(["hello", "--repo", str(git_repo.path), "--boom", "exit", "--code", "4", "--json"]) == 4
    answer = json.loads(capsys.readouterr().out)
    assert answer["ok"] is False and answer["exit_code"] == 4 and "exit" in answer["error"]
    assert ledger.last("hello")["outcome"] == "failed"


@pytest.mark.parametrize("boom", ["returns-false", "returns-text"])
def test_a_command_that_returns_something_other_than_an_exit_code_is_blocked(hello, git_repo, capsys, boom):
    """False would otherwise count as exit 0: a command that meant "it failed" would be recorded as ok."""
    hello()
    assert cli.main(["hello", "--repo", str(git_repo.path), "--boom", boom, "--json"]) == 3
    answer = json.loads(capsys.readouterr().out)
    assert answer["ok"] is False and "not an exit code" in answer["error"]
    assert ledger.last("hello")["outcome"] == "blocked"


@pytest.mark.parametrize("body", [
    "import sys\nsys.exit(0)\n",
    "import sys\ndef register(subparsers):\n    sys.exit(0)\n",
])
def test_a_command_file_that_exits_while_loading_cannot_end_the_run_as_a_success(tmp_path, monkeypatch, hello,
                                                                              git_repo, capsys, body):
    """exit(0) at import would otherwise end every cmem-push command with exit 0 and no ledger row."""
    extra = tmp_path / "quitter_commands"
    extra.mkdir()
    (extra / "quitter.py").write_text(body)
    monkeypatch.setattr(commands, "__path__", [*commands.__path__, str(extra)])
    monkeypatch.delitem(sys.modules, "cmem_push.commands.quitter", raising=False)
    hello()
    assert cli.main(["hello", "--repo", str(git_repo.path), "--json"]) == 0
    assert "quitter.py" in capsys.readouterr().err
    assert cli.main(["quitter", "--json"]) == 3
    assert json.loads(capsys.readouterr().out)["ok"] is False
    assert ledger.last("quitter")["outcome"] == "blocked"


def test_help_prints_the_help_and_no_json_even_when_json_is_asked_for(hello, capsys):
    """Help is not a run of the command: nothing ran, so there is no answer to print."""
    hello()
    assert cli.main(["hello", "--help", "--json"]) == 0
    out = capsys.readouterr().out
    assert "usage:" in out and "--code" in out and "{" not in out
