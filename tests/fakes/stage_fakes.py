"""The `hub` fixture: a stand-in GitHub with state, for the stage and promote tests.

    from fakes.stage_fakes import hub  # noqa: F401

hub points CMEM_PUSH_GH at tests/fakes/stage_hub and gives it a state file. It builds on git_repo:
hub.repo is that repo, and the fake reads heads from its bare origin and really merges there.

hub.open(number, files=None, base="staging", head=None, author="octo", review=("success", "boss"),
         checks=GREEN, **over) -> sha
    Makes a branch off origin/<base> with one commit by the author, pushes it and opens PR <number>.
    files maps a path to its content (default: one new file). review is the cmem-push/review status
    on the head as (state, creator), or None for no status. over sets PR keys: draft, labels, fork,
    title, mergeable (to pin an answer), closes.
hub.commit(number, files, author=None) -> sha   one more commit on that PR's branch
hub.set(**keys)       top-level state: user (who gh is signed in as, default "ci"), permissions
                      ({login: level}; boss is admin, ci has write), default_checks (the check runs of a
                      commit nobody set checks for, default one green run), people ({login: "Name <email>"}),
                      merge_as and squash_author (make a merge go wrong), fail ([{"match", "stderr", "times"}]).
hub.checks(sha, runs), hub.status(sha, context, state, creator)   set what a commit carries
hub.state() -> the whole state; hub.pr(number) -> one PR; hub.calls(match=None) -> logged calls
hub.tip(branch) -> the SHA of a branch in the origin
"""
import json
import re
from pathlib import Path

import pytest

HUB = Path(__file__).resolve().parent / "stage_hub"
GREEN = [{"name": "tests", "status": "completed", "conclusion": "success"}]
RED = [{"name": "tests", "status": "completed", "conclusion": "failure"}]


class Hub:
    def __init__(self, path: Path, repo):
        self.path, self.repo = path, repo
        self._write({"origin": str(repo.origin), "user": "ci", "permissions": {"boss": "admin", "ci": "write"},
                     "prs": {}, "checks": {}, "statuses": {}, "default_checks": GREEN})

    def state(self) -> dict:
        return json.loads(self.path.read_text())

    def _write(self, state: dict) -> None:
        self.path.write_text(json.dumps(state, indent=1))

    def set(self, **keys) -> None:
        self._write({**self.state(), **keys})

    def tip(self, branch: str) -> str:
        return self.repo.git("rev-parse", f"refs/heads/{branch}", cwd=self.repo.origin)

    def commit(self, number, files, author=None) -> str:
        pr = self.state()["prs"][str(number)]
        who, head = author or pr["author"], pr["head"]
        self.repo.git("fetch", "-q", "origin")
        self.repo.git("checkout", "-q", "-B", head, f"origin/{head}" if pr.get("pushed") else f"origin/{pr['base']}")
        for name, content in files.items():
            target = self.repo.path / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content)
            self.repo.git("add", "--", name)
        self.repo.git("commit", "-q", "-m", f"Change for #{number}", "--author", f"{who} <{who}@example.invalid>")
        self.repo.git("push", "-q", "origin", f"{head}:refs/heads/{head}", f"{head}:refs/pull/{number}/head")
        sha = self.repo.git("rev-parse", "HEAD")
        self.repo.git("checkout", "-q", "main")
        self.repo.git("fetch", "-q", "origin")
        state = self.state()
        state["prs"][str(number)]["pushed"] = True
        self._write(state)
        return sha

    def open(self, number, files=None, base="staging", head=None, author="octo", review=("success", "boss"),
             checks=GREEN, **over) -> str:
        state = self.state()
        state["prs"][str(number)] = {"number": number, "title": f"Change {number}", "author": author, "base": base,
                                     "head": head or f"feat/{number}", "draft": False, "labels": [], "fork": False,
                                     "state": "OPEN", **over}
        self._write(state)
        sha = self.commit(number, files or {f"file{number}.txt": f"{number}\n"})
        self.checks(sha, checks)
        if review:
            self.status(sha, "cmem-push/review", *review)
        return sha

    def checks(self, sha, runs) -> None:
        state = self.state()
        state["checks"][sha] = runs
        self._write(state)

    def status(self, sha, context, state_="success", creator="boss", description="") -> None:
        state = self.state()
        state["statuses"].setdefault(sha, []).insert(0, {"context": context, "state": state_, "creator": creator,
                                                         "description": description})
        self._write(state)

    def pr(self, number) -> dict:
        return self.state()["prs"][str(number)]

    def calls(self, match=None) -> list[dict]:
        log = Path(str(self.path) + ".log")
        calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
        return [call for call in calls if match is None or re.search(match, call["joined"])]


@pytest.fixture
def hub(sandbox, git_repo, monkeypatch):
    path = sandbox / "hub.json"
    monkeypatch.setenv("CMEM_PUSH_GH", str(HUB))
    monkeypatch.setenv("CMEM_PUSH_HUB_STATE", str(path))
    return Hub(path, git_repo)
