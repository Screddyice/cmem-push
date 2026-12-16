"""install updates and removes a channel's checkout only while it still is the clone install made there."""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from cmem_push import cli, installed
from fakes.install_fakes import land, only_sandbox_agents, tool_repo  # noqa: F401


def install(capsys, *args):
    capsys.readouterr()
    code = cli.main(["install", "--channel", "staging", *map(str, args), "--json"])
    return code, json.loads(capsys.readouterr().out)


def channel() -> Path:
    return Path(os.environ["CMEM_PUSH_HOME"]) / "channels" / "staging"


def git(path, *args) -> str:
    return subprocess.run(["git", *map(str, args)], cwd=path, check=True, capture_output=True, text=True).stdout.strip()


def another_project(repo, tmp_path):
    other = tmp_path / "other"
    subprocess.run(["git", "init", "-q", str(other)], check=True)
    (other / "theirs.txt").write_text("not cmem-push\n")
    git(other, "add", "theirs.txt")
    git(other, "commit", "-q", "-m", "another project")
    shutil.rmtree(channel())
    git(channel().parent, "clone", "-q", other, channel().name)


def their_own_clone_of_the_tool(repo, tmp_path):
    shutil.rmtree(channel())
    git(channel().parent, "clone", "-q", "-b", "staging", repo.url, channel().name)


def a_worktree_of_their_repo(repo, tmp_path):
    shutil.rmtree(channel())
    repo.git("worktree", "add", "-q", "-b", "theirs", channel(), "origin/staging")


def our_clone_moved_and_linked_back(repo, tmp_path):
    channel().rename(tmp_path / "moved")
    channel().symlink_to(tmp_path / "moved")


def our_clone_pointed_at_their_fork(repo, tmp_path):
    fork = tmp_path / "fork.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(repo.origin), str(fork)], check=True)
    git(channel(), "remote", "set-url", "origin", fork)


def our_clone_without_its_origin(repo, tmp_path):
    git(channel(), "remote", "remove", "origin")


def a_list_written_before_checkouts_were_marked(repo, tmp_path):
    record = channel().parents[1] / "install.json"
    data = json.loads(record.read_text())
    data["made"][str(channel())].pop("mark", None)
    record.write_text(json.dumps(data))


# Every one of these is clean and holds nothing its source lacks, so the check for unsaved work does not protect it.
REPLACED = (another_project, their_own_clone_of_the_tool, a_worktree_of_their_repo, our_clone_moved_and_linked_back,
            our_clone_pointed_at_their_fork, our_clone_without_its_origin, a_list_written_before_checkouts_were_marked)


@pytest.mark.parametrize("replace", REPLACED)
def test_uninstall_keeps_a_folder_that_is_not_the_clone_install_made(replace, tool_repo, tmp_path, capsys):
    assert install(capsys, "--source", tool_repo.url)[0] == 0
    replace(tool_repo, tmp_path)
    held = sorted(path.name for path in channel().iterdir())
    for flags in (["--dry-run"], [], []):  # and a second run does not take it either
        code, out = install(capsys, "--uninstall", *flags)
        assert channel().is_dir() and sorted(path.name for path in channel().iterdir()) == held
        assert str(channel()) not in [action.get("path") for action in out["actions"]]
        assert [kept["path"] for kept in out["kept"]] == [str(channel())]
        assert "remove it yourself" in out["kept"][0]["why"], "it says what to do"
        assert code == 0, "nothing of ours is left"
    assert not installed.launcher().exists(), "what is ours is still removed"


@pytest.mark.parametrize("replace", REPLACED)
def test_install_never_updates_a_folder_that_is_not_the_clone_it_made(replace, tool_repo, tmp_path, capsys):
    assert install(capsys, "--source", tool_repo.url)[0] == 0
    replace(tool_repo, tmp_path)
    land(tool_repo, "staging")
    before = git(channel(), "rev-parse", "HEAD"), git(channel(), "for-each-ref")
    for flags in (["--dry-run"], []):
        code, out = install(capsys, *flags)
        assert code == 3 and str(channel()) in out["error"] and "move it away" in out["error"]
        assert (git(channel(), "rev-parse", "HEAD"), git(channel(), "for-each-ref")) == before, "not even fetched"


def test_a_clone_of_the_tool_that_install_never_recorded_is_not_taken_over(tool_repo, capsys):
    channel().parent.mkdir(parents=True)
    git(channel().parent, "clone", "-q", "-b", "staging", tool_repo.url, channel().name)
    code, out = install(capsys)
    assert code == 3 and "move it away" in out["error"]
    channel().rename(channel().with_name("mine"))
    code, out = install(capsys, "--source", tool_repo.url)
    assert code == 0 and out["actions"][0]["action"] == "clone", "moving it away is all it takes"
    assert install(capsys, "--uninstall")[0] == 0 and not channel().exists()
    assert channel().with_name("mine").is_dir()


def test_a_clone_that_cannot_be_recorded_is_not_left_behind(tool_repo, capsys, monkeypatch):
    """Left there without a record, every later install would have to refuse it as someone else's."""
    def full(self):
        raise OSError("No space left on device")
    monkeypatch.setattr(installed.Made, "save", full)
    code, out = install(capsys, "--source", tool_repo.url)
    assert code == 3 and "No space left" in out["error"] and not channel().exists()
