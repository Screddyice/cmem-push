"""Fixtures for the install and init tests. Import the ones a test file needs:

    from fakes.install_fakes import only_sandbox_agents, tool_repo  # noqa: F401

only_sandbox_agents (autouse once imported; tool_repo also asks for it)
    Clears the variables an agent uses to name a config folder outside the home folder
    (CLAUDE_CONFIG_DIR, CODEX_HOME). The shared sandbox moves HOME but leaves those set, and with
    them set `install` would link test skills into the real folder of whoever runs the tests.
tool_repo
    git_repo turned into a source this tool can be installed from: a copy of src/cmem_push, a
    .cmem-push.json (base staging, production main) and two skills (cmem-pr, cmem-review), committed
    and pushed to main and staging. tool_repo.url is the address to pass as --source; git rewrites
    it to the bare origin, so nothing leaves the machine. land(tool_repo, "staging") adds one commit
    to that branch on the origin and returns its SHA.
"""
import json
import shutil
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src"
SKILL = "---\nname: {name}\ndescription: Test skill {name}.\n---\n\nRun `cmem-push {command}`.\n"


@pytest.fixture(autouse=True)
def only_sandbox_agents(sandbox, monkeypatch):
    from cmem_push import installed
    for name in installed.NAMED:
        monkeypatch.delenv(name, raising=False)
    return sandbox


@pytest.fixture
def tool_repo(git_repo, only_sandbox_agents):
    shutil.copytree(SRC / "cmem_push", git_repo.path / "src" / "cmem_push",
                    ignore=shutil.ignore_patterns("__pycache__"))
    for command in ("pr", "review"):
        skill = git_repo.path / "skills" / f"cmem-{command}" / "SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text(SKILL.format(name=f"cmem-{command}", command=command))
    (git_repo.path / ".cmem-push.json").write_text(json.dumps({"base": "staging", "production": "main"}))
    git_repo.git("add", "-A")
    git_repo.git("commit", "-q", "-m", "the tool")
    git_repo.git("push", "-q", "origin", "main", "main:staging")
    return git_repo


def land(repo, branch, name="change.txt", content="changed\n") -> str:
    """One new commit on the origin's branch, leaving the work tree where it was."""
    was, branch_was = repo.git("rev-parse", "HEAD"), repo.git("rev-parse", "--abbrev-ref", "HEAD")
    repo.git("fetch", "-q", "origin")
    repo.git("checkout", "-q", "--detach", f"origin/{branch}")
    sha = repo.commit(name, content, f"change {name}")
    repo.git("push", "-q", "origin", f"HEAD:{branch}")
    repo.git("checkout", "-q", was if branch_was == "HEAD" else branch_was)  # "HEAD" is a detached commit
    assert repo.git("rev-parse", "HEAD") == was
    return sha
