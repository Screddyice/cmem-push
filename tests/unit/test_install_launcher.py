"""install, third part: the cmem-push launcher on the PATH, and --uninstall, which removes only what install made."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cmem_push import cli
from fakes.install_fakes import only_sandbox_agents, tool_repo  # noqa: F401


def install(capsys, *args):
    capsys.readouterr()
    code = cli.main(["install", *map(str, args), "--json"])
    return code, json.loads(capsys.readouterr().out)


def home() -> Path:
    return Path(os.environ["CMEM_PUSH_HOME"])


def done(out, action):
    return [a["path"] for a in out["actions"] if a["action"] == action]


@pytest.fixture
def machine(sandbox, monkeypatch):
    """One agent (~/.claude) and ~/.local/bin on the PATH. launcher(machine) is where cmem-push goes."""
    (sandbox / ".claude").mkdir()
    monkeypatch.setenv("PATH", os.pathsep.join([str(sandbox / ".local" / "bin"), os.environ["PATH"]]))
    return sandbox


def launcher(machine) -> Path:
    return machine / ".local" / "bin" / "cmem-push"


def test_install_writes_a_launcher_that_runs_the_channels_code(tool_repo, machine, capsys):
    code, out = install(capsys, "--channel", "staging", "--source", tool_repo.url)
    text = launcher(machine).read_text()
    assert code == 0 and done(out, "write") == [str(launcher(machine))] and out["notes"] == []
    assert os.access(launcher(machine), os.X_OK) and text.startswith("#!/bin/sh\n")
    assert str(home() / "channels" / "staging" / "src") in text and sys.executable in text
    assert " -P -m cmem_push " in text, "-P keeps a cmem_push or json.py in the current folder from being imported"
    code, out = install(capsys, "--channel", "staging")
    assert code == 0 and out["actions"] == []


def test_a_bin_folder_that_is_not_on_the_path_is_said(tool_repo, machine, capsys, tmp_path, monkeypatch):
    monkeypatch.setenv("CMEM_PUSH_BIN", str(tmp_path / "bin"))
    code, out = install(capsys, "--channel", "staging", "--source", tool_repo.url)
    assert code == 0 and (tmp_path / "bin" / "cmem-push").is_file() and not launcher(machine).exists()
    assert out["notes"] == [f"{tmp_path / 'bin'} is not on your PATH: add it to run cmem-push by name"]


def test_a_cmem_push_someone_else_put_there_stops_the_install_before_anything_changes(tool_repo, machine, capsys):
    launcher(machine).parent.mkdir(parents=True)
    launcher(machine).write_text("#!/bin/sh\necho mine\n")
    code, out = install(capsys, "--channel", "staging", "--source", tool_repo.url)
    assert code == 3 and str(launcher(machine)) in out["error"] and "CMEM_PUSH_BIN" in out["error"]
    assert launcher(machine).read_text() == "#!/bin/sh\necho mine\n"
    assert not (home() / "channels").exists() and not (machine / ".claude" / "skills").exists()


def test_a_launcher_edited_after_install_is_no_longer_ours(tool_repo, machine, capsys):
    install(capsys, "--channel", "staging", "--source", tool_repo.url)
    launcher(machine).write_text(launcher(machine).read_text() + "# my own change\n")
    code, out = install(capsys, "--channel", "staging")
    assert code == 3 and launcher(machine).read_text().endswith("# my own change\n")


def test_the_launcher_follows_the_channel_installed_last(tool_repo, machine, capsys):
    install(capsys, "--channel", "staging", "--source", tool_repo.url)
    code, out = install(capsys, "--channel", "production", "--source", tool_repo.url)
    assert code == 0 and done(out, "write") == [str(launcher(machine))]
    assert str(home() / "channels" / "production" / "src") in launcher(machine).read_text()


def test_a_dry_run_writes_no_launcher(tool_repo, machine, capsys):
    code, out = install(capsys, "--channel", "staging", "--source", tool_repo.url, "--dry-run")
    assert code == 0 and done(out, "write") == [str(launcher(machine))] and not launcher(machine).parent.exists()


def test_uninstall_removes_what_install_made_and_nothing_else(tool_repo, machine, capsys):
    mine = machine / ".claude" / "skills" / "cmem-pr"
    mine.mkdir(parents=True)
    (mine / "SKILL.md").write_text("my own skill\n")
    install(capsys, "--channel", "staging", "--source", tool_repo.url)
    link, checkout = machine / ".claude" / "skills" / "cmem-review", home() / "channels" / "staging"
    assert link.is_symlink() and checkout.is_dir()
    code, out = install(capsys, "--channel", "staging", "--uninstall")
    assert code == 0 and out["kept"] == []
    assert not launcher(machine).exists() and not link.is_symlink() and not checkout.exists()
    assert done(out, "remove") == [str(launcher(machine)), str(checkout)] and done(out, "unlink") == [str(link)]
    assert (mine / "SKILL.md").read_text() == "my own skill\n"
    assert (home() / "staging" / "ledger.db").is_file(), "the records stay"
    assert json.loads((home() / "install.json").read_text())["made"] == {}
    code, out = install(capsys, "--channel", "staging", "--uninstall")
    assert code == 0 and out["actions"] == []


@pytest.mark.parametrize("work", ("a new file", "a commit", "a stash"))
def test_uninstall_keeps_a_checkout_that_holds_work_and_says_so(work, tool_repo, machine, capsys):
    install(capsys, "--channel", "staging", "--source", tool_repo.url)
    checkout = home() / "channels" / "staging"
    (checkout / "notes.txt").write_text("not committed\n")
    if work != "a new file":
        subprocess.run(["git", "add", "notes.txt"], cwd=checkout, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "mine"] if work == "a commit" else ["git", "stash", "-q"],
                       cwd=checkout, check=True)
    code, out = install(capsys, "--channel", "staging", "--uninstall")
    assert code == 1 and checkout.is_dir()
    assert out["kept"] == [{"path": str(checkout), "why": "it holds work that is not at its source"}]
    assert not launcher(machine).exists(), "the rest is still removed"


def test_uninstall_of_a_checkout_whose_git_folder_is_gone_says_what_it_removed_and_kept(tool_repo, machine, capsys):
    install(capsys, "--channel", "staging", "--source", tool_repo.url)
    checkout, link = home() / "channels" / "staging", machine / ".claude" / "skills" / "cmem-review"
    shutil.rmtree(checkout / ".git")
    capsys.readouterr()
    code = cli.main(["install", "--channel", "staging", "--uninstall"])
    said = capsys.readouterr()
    text = said.out + said.err
    assert code == 3 and checkout.is_dir() and not launcher(machine).exists() and not link.is_symlink()
    assert "Nothing was changed" not in text, text
    assert f"removed {launcher(machine)}" in text and f"removed {link}" in text
    assert f"kept {checkout}: it is no longer a git checkout" in text
    code, out = install(capsys, "--channel", "staging", "--uninstall")
    assert code == 3 and out["actions"] == [], "what was removed is not listed again"
    assert out["kept"] == [{"path": str(checkout), "why": out["kept"][0]["why"]}] and ".git" in out["kept"][0]["why"]


def test_uninstall_keeps_a_launcher_or_link_that_was_changed_since(tool_repo, machine, capsys):
    install(capsys, "--channel", "staging", "--source", tool_repo.url)
    launcher(machine).write_text("#!/bin/sh\necho mine now\n")
    link = machine / ".claude" / "skills" / "cmem-pr"
    link.unlink()
    link.symlink_to(machine)
    code, out = install(capsys, "--channel", "staging", "--uninstall")
    assert code == 0, "what a person changed is theirs, so nothing of ours is left"
    assert launcher(machine).read_text() == "#!/bin/sh\necho mine now\n" and os.readlink(link) == str(machine)
    assert {kept["path"] for kept in out["kept"]} == {str(launcher(machine)), str(link)}


def test_uninstall_of_one_channel_leaves_the_other(tool_repo, machine, capsys):
    install(capsys, "--channel", "staging", "--source", tool_repo.url)
    install(capsys, "--channel", "production", "--source", tool_repo.url)
    code, out = install(capsys, "--channel", "staging", "--uninstall")
    assert code == 0 and done(out, "remove") == [str(home() / "channels" / "staging")] and done(out, "unlink") == []
    assert launcher(machine).exists() and (machine / ".claude" / "skills" / "cmem-pr").is_symlink()
    assert (home() / "channels" / "production").is_dir()


def test_a_dry_run_of_uninstall_removes_nothing(tool_repo, machine, capsys):
    install(capsys, "--channel", "staging", "--source", tool_repo.url)
    code, out = install(capsys, "--channel", "staging", "--uninstall", "--dry-run")
    assert code == 0 and len(done(out, "remove")) == 2 and len(done(out, "unlink")) == 2
    assert launcher(machine).exists() and (home() / "channels" / "staging").is_dir()
    assert (machine / ".claude" / "skills" / "cmem-pr").is_symlink()


def test_uninstall_leaves_a_channel_folder_it_did_not_clone(machine, capsys):
    theirs = home() / "channels" / "staging"
    theirs.mkdir(parents=True)
    code, out = install(capsys, "--channel", "staging", "--uninstall")
    assert code == 0 and theirs.is_dir() and out["actions"] == []
    assert out["kept"] == [{"path": str(theirs), "why": "install did not clone it"}]
