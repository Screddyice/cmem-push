"""install, first half: the channel's checkout and its ledger. Links and the launcher have their own files."""
import json
import os
import sqlite3
from pathlib import Path

import pytest

from cmem_push import assets, cli
from fakes.install_fakes import land, only_sandbox_agents, tool_repo  # noqa: F401


def install(capsys, *args):
    capsys.readouterr()
    code = cli.main(["install", *map(str, args), "--json"])
    return code, json.loads(capsys.readouterr().out)


def home() -> Path:
    return Path(os.environ["CMEM_PUSH_HOME"])


def git(path, *args) -> str:
    import subprocess
    return subprocess.run(["git", *args], cwd=path, check=True, capture_output=True, text=True).stdout.strip()


def test_a_first_install_clones_the_channels_branch_and_builds_its_ledger(tool_repo, capsys):
    staged = land(tool_repo, "staging")
    code, out = install(capsys, "--channel", "staging", "--source", tool_repo.url)
    checkout = home() / "channels" / "staging"
    assert code == 0 and out["ok"] is True
    assert git(checkout, "rev-parse", "HEAD") == staged and git(checkout, "branch", "--show-current") == "staging"
    assert out["channel"] == "staging" and out["checkout"] == str(checkout) and out["source"] == tool_repo.url
    assert out["branch"] == "staging" and out["sha"] == staged and out["was"] is None and out["dry_run"] is False
    assert [a["action"] for a in out["actions"]] == ["clone", "migrate", "write"]
    with sqlite3.connect(home() / "staging" / "ledger.db") as db:  # that channel's ledger, not the one this run logs to
        assert db.execute("SELECT count(*) FROM schema_migrations").fetchone()[0] == len(out["actions"][1]["applied"]) > 0


def test_the_production_channel_is_the_default_and_follows_the_production_branch(tool_repo, capsys):
    land(tool_repo, "staging")
    code, out = install(capsys, "--source", tool_repo.url)
    assert code == 0 and out["channel"] == "production" and out["branch"] == "main"
    assert out["sha"] == tool_repo.git("rev-parse", "origin/main")
    assert not (home() / "channels" / "staging").exists()


def test_a_second_install_fast_forwards_and_a_third_changes_nothing(tool_repo, capsys):
    _, first = install(capsys, "--channel", "staging", "--source", tool_repo.url)
    newer = land(tool_repo, "staging")
    code, second = install(capsys, "--channel", "staging")  # no --source: it follows what it was cloned from
    assert code == 0 and second["was"] == first["sha"] and second["sha"] == newer
    assert second["source"] == tool_repo.url and second["actions"][0]["action"] == "update"
    assert git(home() / "channels" / "staging", "rev-parse", "HEAD") == newer
    code, third = install(capsys, "--channel", "staging")
    assert code == 0 and third["was"] == third["sha"] == newer
    assert third["actions"] == [], "nothing moved and the ledger was already built"


def test_a_dry_run_of_a_first_install_creates_nothing(tool_repo, capsys):
    code, out = install(capsys, "--channel", "staging", "--source", tool_repo.url, "--dry-run")
    assert code == 0 and out["dry_run"] is True and out["sha"] is None
    assert [a["action"] for a in out["actions"]] == ["clone", "migrate", "write"]
    assert not (home() / "channels").exists() and not (home() / "staging").exists()
    assert not Path(out["launcher"]).parent.exists() and not (home() / "install.json").exists()


def test_a_dry_run_of_an_update_says_what_would_move_and_moves_nothing(tool_repo, capsys):
    _, first = install(capsys, "--channel", "staging", "--source", tool_repo.url)
    newer = land(tool_repo, "staging")
    checkout = home() / "channels" / "staging"
    code, out = install(capsys, "--channel", "staging", "--dry-run")
    assert code == 0 and out["was"] == first["sha"] and out["sha"] == newer
    assert out["actions"][0]["action"] == "update"
    assert git(checkout, "rev-parse", "HEAD") == first["sha"]
    assert git(checkout, "rev-parse", "origin/staging") == first["sha"], "a dry run does not even fetch"


def test_text_output_says_would_only_in_a_dry_run(tool_repo, capsys):
    assert cli.main(["install", "--channel", "staging", "--source", tool_repo.url, "--dry-run"]) == 0
    assert "would clone" in capsys.readouterr().out
    assert cli.main(["install", "--channel", "staging", "--source", tool_repo.url]) == 0
    said = capsys.readouterr().out
    assert "cloned" in said and "would" not in said


def test_a_folder_that_is_not_a_checkout_is_left_alone(tool_repo, capsys):
    mine = home() / "channels" / "staging" / "notes.txt"
    mine.parent.mkdir(parents=True)
    mine.write_text("mine\n")
    code, out = install(capsys, "--channel", "staging", "--source", tool_repo.url)
    assert code == 3 and "not a checkout" in out["error"]
    assert mine.read_text() == "mine\n"


def test_a_source_that_is_not_this_tool_is_refused_and_its_clone_removed(git_repo, capsys):
    code, out = install(capsys, "--channel", "staging", "--source", git_repo.url)
    assert code == 2 and "not a cmem-push checkout" in out["error"]
    assert not (home() / "channels" / "staging").exists()
    assert not (home() / "staging" / "ledger.db").exists()


def test_a_channel_branch_that_does_not_hold_the_tool_is_refused_and_its_clone_removed(tool_repo, capsys):
    """The default branch has the tool, but the branch this channel follows does not (an old or empty staging)."""
    tool_repo.git("checkout", "-q", "--orphan", "bare")
    tool_repo.git("rm", "-q", "-r", "-f", ".")
    tool_repo.commit("README.md", "nothing here yet\n", "an empty staging")
    tool_repo.git("push", "-q", "-f", "origin", "HEAD:staging")
    tool_repo.git("checkout", "-q", "main")
    code, out = install(capsys, "--channel", "staging", "--source", tool_repo.url)
    assert code == 2 and "staging" in out["error"] and "not a cmem-push checkout" in out["error"]
    assert not (home() / "channels" / "staging").exists() and not (home() / "install.json").exists()
    assert not (home() / "staging" / "ledger.db").exists()


def test_an_update_that_would_take_the_tool_away_is_refused_and_the_checkout_stays(tool_repo, capsys):
    _, first = install(capsys, "--channel", "staging", "--source", tool_repo.url)
    tool_repo.git("fetch", "-q", "origin")
    tool_repo.git("checkout", "-q", "--detach", "origin/staging")
    tool_repo.git("rm", "-q", "src/cmem_push/__main__.py")
    tool_repo.git("commit", "-q", "-m", "the tool moved away")
    tool_repo.git("push", "-q", "origin", "HEAD:staging")
    tool_repo.git("checkout", "-q", "main")
    checkout = home() / "channels" / "staging"
    code, out = install(capsys, "--channel", "staging")
    assert code == 2 and "not a cmem-push checkout" in out["error"] and first["sha"][:8] in out["error"]
    assert git(checkout, "rev-parse", "HEAD") == first["sha"] and (checkout / "src/cmem_push/__main__.py").is_file()


def test_a_different_source_for_a_channel_that_is_installed_is_refused(tool_repo, capsys, tmp_path):
    install(capsys, "--channel", "staging", "--source", tool_repo.url)
    code, out = install(capsys, "--channel", "staging", "--source", tool_repo.origin)
    assert code == 2 and tool_repo.url in out["error"] and "uninstall" in out["error"]


def test_a_checkout_with_commits_of_its_own_is_never_overwritten(tool_repo, capsys):
    install(capsys, "--channel", "staging", "--source", tool_repo.url)
    checkout = home() / "channels" / "staging"
    (checkout / "local.txt").write_text("my own work\n")
    git(checkout, "add", "local.txt")
    git(checkout, "commit", "-q", "-m", "local work")
    mine = git(checkout, "rev-parse", "HEAD")
    land(tool_repo, "staging")
    code, out = install(capsys, "--channel", "staging")
    assert code == 3 and "fast-forward" in out["error"]
    assert git(checkout, "rev-parse", "HEAD") == mine and (checkout / "local.txt").exists()


def test_without_a_source_it_installs_from_where_this_code_came_from(tool_repo, capsys, monkeypatch):
    monkeypatch.setattr(assets, "ROOT", tool_repo.path)
    code, out = install(capsys, "--channel", "staging")
    assert code == 0 and out["source"] == tool_repo.url


def test_code_that_is_not_in_a_checkout_needs_a_source(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(assets, "ROOT", tmp_path)
    code, out = install(capsys, "--channel", "staging")
    assert code == 2 and "--source" in out["error"]
    assert not (home() / "channels").exists()


def test_a_local_path_is_a_source_too_and_is_stored_in_full(tool_repo, capsys, monkeypatch):
    monkeypatch.chdir(tool_repo.path.parent)
    code, out = install(capsys, "--channel", "production", "--source", tool_repo.path.name)
    assert code == 0 and out["source"] == str(tool_repo.path)


@pytest.mark.parametrize("flags", (["--channel", "dev"], ["--source", "--upload-pack=x"]))
def test_a_channel_or_source_that_cannot_be_right_is_a_usage_error(flags, capsys):
    assert cli.main(["install", *flags]) == 2
    assert not (home() / "channels").exists()
