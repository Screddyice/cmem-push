"""A small world of open PRs for the triage and resolve tests: real branches in the throwaway repo
and fake gh answers that describe them.

    from fakes.pr_fakes import pr_world  # noqa: F401

    def test_x(pr_world):
        pr = pr_world.pr(7, [("app.py", "new text\\n")], author="octo")   # one commit per edit
        pr_world.checks(7, [("test", "failure")])                          # default: one green check
        pr_world.comments(7, [{"author": "maint", "body": "hold on", "association": "OWNER"}])
        pr_world.threads(7, [{"author": "bugbot", "bot": True, "body": "leak", "path": "app.py"}])
        pr_world.publish()                                                 # writes the gh rules

pr() branches from origin/<base>, pushes the head as refs/pull/<n>/head and as the branch pr-<n>,
and returns the PR as gh would describe it. A commit the origin has and nobody set checks for has no
checks yet; one it does not have is refused, as GitHub does.
publish() may be called again after a change. The
signed-in account is "maint", an admin, unless publish(permission=...) says otherwise.
"""
import json

import pytest

FIELDS = {"state": "OPEN", "isDraft": False, "mergeable": "MERGEABLE", "labels": [], "body": "What and why.",
          "maintainerCanModify": True, "isCrossRepository": False, "closingIssuesReferences": [],
          "updatedAt": "2026-12-10T00:00:00Z"}


class PrWorld:
    def __init__(self, repo, fake_gh):
        self.repo, self.gh, self.slug = repo, fake_gh, repo.slug
        self.prs, self._checks, self._comments, self._threads = {}, {}, {}, {}

    def pr(self, number, edits, author="octo", base="main", title=None, **over) -> dict:
        repo = self.repo
        repo.git("checkout", "-q", "-B", f"pr-{number}", f"origin/{base}")
        for at, (name, content) in enumerate(edits, 1):
            repo.commit(name, content, f"pr {number} commit {at}")
        sha = repo.git("rev-parse", "HEAD")
        repo.git("push", "-q", "-f", "origin", f"HEAD:refs/pull/{number}/head", f"HEAD:refs/heads/pr-{number}")
        repo.git("checkout", "-q", "main")
        self.prs[number] = {**FIELDS, "number": number, "title": title or f"Change {number}",
                            "url": f"https://github.com/{self.slug}/pull/{number}", "author": {"login": author},
                            "baseRefName": base, "headRefName": f"pr-{number}", "headRefOid": sha,
                            "headRepositoryOwner": {"login": self.slug.split("/")[0]}, **over}
        return self.prs[number]

    def checks(self, where, runs) -> None:
        """runs are (name, conclusion); conclusion None means still running. where is a PR number or a SHA."""
        sha = self.prs[where]["headRefOid"] if isinstance(where, int) else where
        self._checks[sha] = [{"name": name, "status": "completed" if conclusion else "in_progress",
                              "conclusion": conclusion} for name, conclusion in runs]

    def comments(self, number, comments) -> None:
        self._comments[number] = [
            {"id": at, "user": {"login": c["author"]}, "author_association": c.get("association", "NONE"),
             "body": c.get("body", ""), "created_at": c.get("at", "2026-12-11T00:00:00Z")}
            for at, c in enumerate(comments, 1)]

    def threads(self, number, threads) -> None:
        self._threads[number] = [
            {"isResolved": t.get("resolved", False), "path": t.get("path", "app.py"), "comments": {"nodes": [
                {"author": {"login": t["author"], "__typename": "Bot" if t.get("bot") else "User"},
                 "body": t.get("body", "")}]}} for t in threads]

    def publish(self, permission="admin", login="maint") -> None:
        gh, slug = self.gh, self.slug
        state = json.loads(gh.state.read_text())
        state["rules"] = [rule for rule in state["rules"] if not rule.get("world")]
        gh.state.write_text(json.dumps(state))
        rules = [(r"^api user$", {"login": login}),
                 (rf"^api repos/{slug}/collaborators/{login}/permission$", {"permission": permission})]
        for base in sorted({"main", "staging", *(pr["baseRefName"] for pr in self.prs.values())}):
            rules.append((rf"^pr list --repo {slug} --state open --base {base} ",
                          [pr for pr in self.prs.values() if pr["baseRefName"] == base and pr["state"] == "OPEN"]))
        owner, _, name = slug.partition("/")
        for number, pr in self.prs.items():
            rules.append((rf"^pr view {number} --repo {slug} ", pr))
            rules.append((rf"^api repos/{slug}/issues/{number}/comments", self._comments.get(number, [])))
            rules.append((rf"^api graphql .* -f owner={owner} -f name={name} -F number={number}$",
                          {"data": {"repository": {"pullRequest": {
                              "reviewThreads": {"nodes": self._threads.get(number, [])}}}}}))
            self._checks.setdefault(pr["headRefOid"], [{"name": "test", "status": "completed", "conclusion": "success"}])
        for sha, runs in self._checks.items():
            rules.append((rf"^api repos/{slug}/commits/{sha}/check-runs", {"total_count": len(runs), "check_runs": runs}))
        state = json.loads(gh.state.read_text())
        state["rules"] += [{"match": match, "stdout": out, "stderr": "", "code": 0, "times": None, "world": True}
                           for match, out in rules]
        state["rules"].append({"match": rf"^api repos/{slug}/commits/[0-9a-f]+/check-runs", "world": True,
                               "stdout": {"total_count": 0, "check_runs": []}, "commits": str(self.repo.origin)})
        gh.state.write_text(json.dumps(state))


@pytest.fixture
def pr_world(git_repo, fake_gh):
    return PrWorld(git_repo, fake_gh)
