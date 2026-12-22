"""Shared fixtures for every part of cmem-push. Build on them; they never need editing.

sandbox (autouse)
    Each test gets a temp HOME and CMEM_PUSH_HOME, a global git identity, CMEM_PUSH_GH pointed at
    the fake gh (tests/fakes/gh) with an empty rule list, and CMEM_PUSH_DEVIN pointed at a missing
    file. Every other CMEM_PUSH_* variable, inherited GIT_* variables, GitHub logins and tokens, and
    CLAUDE_CONFIG_DIR, CODEX_HOME and XDG_CONFIG_HOME are cleared, so no test can reach the real gh,
    Devin, JEV, jury, your agent folders or your own ledger. Returns the temp HOME.
fake_gh
    Controller for the fake gh. fake_gh.rule(match, stdout="", stderr="", code=0, times=None,
    first=False, commits=None) adds a rule: `match` is a regex searched in the argv joined by spaces, stdout is
    text or any JSON value, and `times=N` makes the rule answer only its first N matches so a later
    rule answers the next call. `commits=<git repo>` makes it refuse a commit that repo does not
    have. The first live match wins; `first=True` puts the rule ahead of the
    others. An unmatched call exits 1. Like the real gh, a `pr view` or `pr list` with `--json` prints
    only the fields named, and `pr list` keeps only the pull requests those flags asked for.
    fake_gh.calls(match=None) returns the logged calls, each {"argv", "joined", "stdin", "rule", "code"}.
git_repo
    Throwaway repo. git_repo.path is a work tree on `main`; `main` and `staging` are pushed to a
    bare origin (git_repo.origin) and origin/HEAD points at main. The origin URL reads
    https://github.com/acme/widget.git (git_repo.slug == "acme/widget") and git rewrites it to the
    bare repo, so fetch and push work offline. git_repo.git(*args) runs git there and returns
    stdout; git_repo.commit(name, content, message) writes a file, commits it and returns the SHA.
run_cli
    run_cli(*args, cwd=None, env=None, input=None) -> (code, stdout, stderr). Runs the real CLI
    (python -m cmem_push) in a subprocess, from an empty temp directory unless cwd is given.
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
SRC = TESTS.parent / "src"
FAKE_GH = TESTS / "fakes" / "gh"
# Who is signed in, and settings that point outside HOME: your own agent folders and logins.
OUTSIDE = {"GITHUB_ACTOR", "GITHUB_EVENT_NAME", "GH_TOKEN", "GITHUB_TOKEN", "CLAUDE_CONFIG_DIR", "CODEX_HOME", "XDG_CONFIG_HOME"}


@pytest.fixture(autouse=True)
def sandbox(tmp_path_factory, monkeypatch):
    home = tmp_path_factory.mktemp("home")
    for name in list(os.environ):
        if name.startswith(("CMEM_PUSH_", "GIT_")) or name in OUTSIDE:
            monkeypatch.delenv(name)
    state = home / "fake-gh.json"
    state.write_text(json.dumps({"rules": []}))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CMEM_PUSH_HOME", str(home / ".cmem-push"))
    monkeypatch.setenv("CMEM_PUSH_GH", str(FAKE_GH))
    monkeypatch.setenv("CMEM_PUSH_FAKE_GH_STATE", str(state))
    monkeypatch.setenv("CMEM_PUSH_DEVIN", str(home / "no-devin"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    (home / ".gitconfig").write_text(
        "[user]\n\tname = Test\n\temail = test@example.invalid\n"
        "[init]\n\tdefaultBranch = main\n[commit]\n\tgpgsign = false\n"
    )
    return home


class FakeGh:
    def __init__(self, state: Path):
        self.state, self.log = state, Path(str(state) + ".log")

    def rule(self, match, stdout="", stderr="", code=0, times=None, first=False, commits=None):
        data = json.loads(self.state.read_text())
        rule = {"match": match, "stdout": stdout, "stderr": stderr, "code": code, "times": times,
                "commits": commits and str(commits)}
        data["rules"].insert(0 if first else len(data["rules"]), rule)
        self.state.write_text(json.dumps(data))

    def calls(self, match=None):
        if not self.log.exists():
            return []
        calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        return [c for c in calls if match is None or re.search(match, c["joined"])]


@pytest.fixture
def fake_gh(sandbox):
    return FakeGh(Path(os.environ["CMEM_PUSH_FAKE_GH_STATE"]))


class GitRepo:
    slug = "acme/widget"
    url = "https://github.com/acme/widget.git"

    def __init__(self, path: Path, origin: Path):
        self.path, self.origin = path, origin

    def git(self, *args, cwd=None):
        done = subprocess.run(["git", *map(str, args)], cwd=cwd or self.path, check=True,
                              capture_output=True, text=True)
        return done.stdout.strip()

    def commit(self, name="file.txt", content="content\n", message="change"):
        target = self.path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
        self.git("add", "--", name)
        self.git("commit", "-m", message)
        return self.git("rev-parse", "HEAD")


@pytest.fixture
def git_repo(sandbox, tmp_path_factory):
    base = tmp_path_factory.mktemp("repo")
    origin, work = base / "origin.git", base / "work"
    with open(sandbox / ".gitconfig", "a") as fh:
        fh.write(f'[url "{origin}"]\n\tinsteadOf = {GitRepo.url}\n')
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(work)], check=True)
    repo = GitRepo(work.resolve(), origin)
    repo.git("remote", "add", "origin", GitRepo.url)
    repo.commit("README.md", "# widget\n", "first commit")
    repo.git("push", "-q", "origin", "main", "main:staging")
    repo.git("fetch", "-q", "origin")
    repo.git("remote", "set-head", "origin", "main")
    return repo


@pytest.fixture
def run_cli(tmp_path_factory):
    def run(*args, cwd=None, env=None, input=None):
        full = {**os.environ, **(env or {})}
        full["PYTHONPATH"] = os.pathsep.join(filter(None, [str(SRC), full.get("PYTHONPATH")]))
        done = subprocess.run([sys.executable, "-m", "cmem_push", *map(str, args)],
                              cwd=cwd or tmp_path_factory.mktemp("cwd"), env=full, input=input,
                              capture_output=True, text=True, timeout=120)
        return done.returncode, done.stdout, done.stderr
    return run
