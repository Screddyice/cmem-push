"""A pull request for the review tests: a pushed branch and the fake gh's answers about it.

    from fakes.review_fakes import scene  # noqa: F401

scene
    The work tree is on the branch feat/retry, cut from origin/staging, and CMEM_PUSH_ACTOR is octo, an
    admin. scene.head(name, content) commits a file, pushes the branch and makes that commit the head
    of PR 7 for the fake gh, with its statuses and check runs; call it again for a new head. scene.at()
    does the same for the commit that is checked out. scene.pull(view) adds one more pull request: a call
    about one that was not added, or a status on a commit that does not exist, fails.
    scene.statuses() are the statuses the command set, scene.comments() the comment bodies it posted.
"""
import re

import pytest

CHECKS = {"total_count": 1, "check_runs": [{"name": "ci", "status": "completed", "conclusion": "success"}]}
NO_THREADS = {"data": {"repository": {"pullRequest": {"reviewThreads": {
    "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": []}}}}}
NO_EVENTS = {"data": {"repository": {"pullRequest": {"timelineItems": {"nodes": []}}}}}


class Scene:
    slug, number, branch, base = "acme/widget", 7, "feat/retry", "staging"

    def __init__(self, repo, gh):
        self.repo, self.gh, self.sha = repo, gh, None
        repo.git("checkout", "-q", "-b", self.branch, f"origin/{self.base}")
        gh.rule(r"^api repos/acme/widget/collaborators/octo/permission", {"permission": "admin"})
        # The work tree, not origin: some tests leave the head out of origin on purpose.
        gh.rule(r"^api repos/acme/widget/statuses/[0-9a-f]{40} --method POST", {}, commits=repo.path)
        gh.rule(r"^api repos/acme/widget/commits/[0-9a-f]{40}/statuses", [])  # as GitHub: also for a commit it does not know

    def head(self, name="app.py", content="print('a')\n", **more):
        self.repo.commit(name, content, f"change {name}")
        return self.at(**more)

    def at(self, statuses=(), checks=CHECKS, threads=NO_THREADS, push=True, **pr):
        """Make the commit that is checked out the head of the PR. push=False leaves origin's branch alone."""
        self.sha = self.repo.git("rev-parse", "HEAD")
        if push:
            self.repo.git("push", "-q", "origin", f"HEAD:refs/heads/{self.branch}")
        view = {"number": self.number, "title": "Fix retries", "body": "Caps the retry loop.", "state": "OPEN",
                "url": f"https://example.test/{self.slug}/pull/{self.number}", "isDraft": False,
                "author": {"login": "octo"}, "baseRefName": self.base, "headRefName": self.branch,
                "headRefOid": self.sha, "labels": [], "isCrossRepository": False, **pr}
        self.pull(view, statuses, checks, threads)
        return self.sha

    def pull(self, view, statuses=(), checks=CHECKS, threads=NO_THREADS):
        """The fake gh's answers about one pull request, asked for by its number or its branch."""
        number, sha, rule = view["number"], view["headRefOid"], self.gh.rule
        rule(rf"^pr view ({number}|{re.escape(view['headRefName'])}) --repo {self.slug} ", view, first=True)
        rule(rf"^api repos/{self.slug}/commits/{sha}/statuses", list(statuses), first=True)
        rule(rf"^api repos/{self.slug}/commits/{sha}/check-runs", checks, first=True)
        owner, _, repo = self.slug.partition("/")
        rule(rf"(?s)^api graphql .*reviewThreads.* -f owner={owner} -f name={repo} -F number={number}( |$)",
             threads, first=True)
        rule(rf"(?s)^api graphql .*timelineItems.* -f owner={owner} -f name={repo} -F number={number}( |$)",
             NO_EVENTS)  # not first: a test's own answer stays
        rule(rf"^pr comment {number} --repo {self.slug} ", "")

    def statuses(self):
        found = []
        for call in self.gh.calls(r"/statuses/[0-9a-f]{40} --method POST"):
            fields = dict(arg.split("=", 1) for arg in call["argv"] if "=" in arg)
            found.append({"sha": call["argv"][1].rpartition("/")[2], **fields})
        return found

    def comments(self):
        return [call["stdin"] for call in self.gh.calls(r"^pr comment ")]


@pytest.fixture
def scene(git_repo, fake_gh, monkeypatch):
    monkeypatch.setenv("CMEM_PUSH_ACTOR", "octo")
    return Scene(git_repo, fake_gh)
