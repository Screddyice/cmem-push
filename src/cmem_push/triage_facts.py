"""What triage knows about an open PR before any model is asked: facts from GitHub and git.

    prs = triage_facts.open_prs(slug, [cfg.base, cfg.production])
    shapes = {pr["number"]: triage_facts.shape(repo, pr, head_ref, base_ref) for pr in prs}
    facts = triage_facts.gather(repo, slug, cfg, pr, shapes, base_ref, triage_facts.Checks(slug), approved)

Every read that fails raises (exit 3). A fact that could not be read is never reported as empty.
Comments and threads are kept whole: triage_verdict checks them for a secret before it cuts them.
"""
import re
import time

from . import gh, gitio, paths, triage_landed

FIELDS = gh.PR_FIELDS + ",maintainerCanModify,isCrossRepository,closingIssuesReferences,updatedAt,headRepositoryOwner"
WAIT = 3    # seconds between two asks for a mergeable state GitHub has not worked out yet
ASKS = 3    # how often it is asked before "unknown" is reported
MAINTAINERS = ("OWNER", "MEMBER", "COLLABORATOR")
_FAILED = ("failure", "timed_out", "cancelled", "startup_failure")
_SLUG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*$")
_THREADS = ("query($owner:String!,$name:String!,$number:Int!){repository(owner:$owner,name:$name){"
            "pullRequest(number:$number){reviewThreads(first:100){nodes{isResolved path "
            "comments(first:1){nodes{author{login __typename} body}}}}}}}")


def _repo(slug) -> str:
    if not _SLUG.match(str(slug)) or ".." in str(slug):
        raise gh.GhError(f"refusing the repo {slug!r}: not an owner/name")
    return str(slug)


checked_slug = _repo  # for the other triage modules


def open_prs(slug, branches, fields=FIELDS) -> list[dict]:
    """Open PRs into any of the branches, each once, by number, with the fields asked for."""
    found = {}
    for branch in dict.fromkeys(branches):
        for pr in gh.pr_list(slug, base=branch, fields=fields):
            found[int(pr["number"])] = pr
    return [found[number] for number in sorted(found)]


def shape(repo, pr, head_ref, base_ref) -> dict:
    """What the PR changes, read from git: the fork point, the files and the hunks."""
    head = gitio.head_sha(repo, head_ref)
    fork = gitio.merge_base(repo, base_ref, head)
    return {"number": int(pr["number"]), "title": str(pr.get("title") or ""), "head": head, "fork": fork,
            "base": str(pr.get("baseRefName") or ""),
            "names": gitio.diff_names(repo, fork, head), "hunks": triage_landed.hunks(repo, fork, head)}


class Checks:
    """Check runs by commit, read once each: every PR is compared with the same base."""

    def __init__(self, slug):
        self.slug, self.seen = slug, {}

    def runs(self, sha) -> list[dict]:
        if sha not in self.seen:
            self.seen[sha] = gh.check_runs(self.slug, sha)
        return self.seen[sha]


def ci(checks: Checks, head_sha, base_sha) -> dict:
    """The checks on the head. A check that fails on the base as well is not the PR's failure."""
    runs = checks.runs(head_sha)
    failed = [run["name"] for run in runs if run["conclusion"] in _FAILED]
    pending = [run["name"] for run in runs if run["status"] != "completed" or run["conclusion"] in (None, "action_required")]
    on_base = {run["name"] for run in checks.runs(base_sha) if run["conclusion"] in _FAILED} if failed else set()
    failing = [{"name": name, "on_base": name in on_base} for name in failed]
    own = [f["name"] for f in failing if not f["on_base"]]
    if not runs:
        state, summary = "none", "no checks"
    elif own:
        state = "failing"
        summary = "failing: " + ", ".join(f["name"] + (" (also fails on the base)" if f["on_base"] else "") for f in failing)
    elif failing:  # still "pending" while a check runs, but the summary keeps the base's failures
        state, summary = "pending" if pending else "base", "failing only where the base fails too: " + ", ".join(failed)
    elif pending:
        state, summary = "pending", ""
    else:
        state, summary = "green", f"green ({len(runs)})"
    if pending:
        summary = "; ".join(filter(None, [summary, "pending: " + ", ".join(pending)]))
    return {"state": state, "failing": failing, "pending": pending, "summary": summary}


def comments(slug, number) -> list[dict]:
    """The conversation on the PR, oldest first: {"author", "association", "created_at", "body"}."""
    found = gh.api(f"repos/{_repo(slug)}/issues/{int(number)}/comments?per_page=100", paginate=True)
    try:
        return [{"author": (c.get("user") or {}).get("login", ""), "association": c.get("author_association") or "",
                 "created_at": c.get("created_at") or "", "body": c.get("body") or ""} for c in found]
    except (TypeError, AttributeError):
        raise gh.GhError(f"gh gave an unexpected answer for the comments on #{number}") from None


def threads(slug, number) -> list[dict]:
    """Unresolved review threads: {"author", "bot", "path", "body"} from the comment that opened each."""
    owner, _, name = _repo(slug).partition("/")
    found = gh.api("graphql", "POST", {"query": _THREADS, "owner": owner, "name": name, "number": int(number)})
    try:
        nodes = found["data"]["repository"]["pullRequest"]["reviewThreads"]["nodes"]
        opened = [(node, (node["comments"]["nodes"] or [{}])[0]) for node in nodes if not node["isResolved"]]
        return [{"author": (first.get("author") or {}).get("login", ""),
                 "bot": (first.get("author") or {}).get("__typename") == "Bot",
                 "path": node.get("path") or "", "body": first.get("body") or ""} for node, first in opened]
    except (KeyError, TypeError, AttributeError):
        why = found.get("errors") if isinstance(found, dict) else None
        raise gh.GhError(f"cannot read the review threads on #{number}: {str(why or 'unexpected answer')[:200]}") from None


def mergeable(slug, pr) -> str:
    """MERGEABLE, CONFLICTING or UNKNOWN. GitHub works it out in the background, so unknown is asked again."""
    state = str(pr.get("mergeable") or "UNKNOWN")
    for _ in range(ASKS - 1):
        if state != "UNKNOWN":
            break
        time.sleep(WAIT)
        state = gh.pr_mergeable(slug, pr["number"])
    return state


def gather(repo, slug, cfg, pr, shapes, base_ref, checks, approved=False, patch_ids=None) -> dict:
    """Every fact about one open PR. shapes holds shape() of every open PR, this one included."""
    number = int(pr["number"])
    mine, author = shapes[number], (pr.get("author") or {}).get("login", "")
    names, rules = mine["names"], cfg["paths"]
    size = paths.measure(repo, mine["fork"], mine["head"], exclude=[*rules["generated"], *cfg["limits"]["exclude"]])
    said = comments(slug, number)
    others = []
    for other in shapes.values():
        both = sorted(set(names) & set(other["names"]))
        if other["number"] != number and both:
            others.append({"pr": other["number"], "title": other["title"], "files": both,
                           **triage_landed.overlap(mine["hunks"], other["hunks"])})
    there = triage_landed.already_there(repo, number, mine["head"], base_ref, patch_ids)
    labels = [label.get("name", "") for label in pr.get("labels") or []]
    return {
        "number": number, "title": mine["title"], "author": author, "draft": bool(pr.get("isDraft")),
        "base": pr.get("baseRefName") or "", "head": mine["head"], "labels": labels, "hold_label": "hold" in labels,
        "may_edit": not pr.get("isCrossRepository") or bool(pr.get("maintainerCanModify")),
        "mergeable": mergeable(slug, pr),
        "ci": ci(checks, mine["head"], gitio.head_sha(repo, base_ref)),
        "files": names, "size": {"bytes": size.bytes, "files": size.files, "left_out": len(size.left_out)},
        "issues": [int(issue["number"]) for issue in pr.get("closingIssuesReferences") or []],
        "threads": threads(slug, number), "comments": said,
        "maintainer_comments": [{"author": c["author"], "created_at": c["created_at"], "body": c["body"]}
                                for c in said if c["association"] in MAINTAINERS and c["author"] != author][-5:],
        "groups": paths.groups(names, **{group: rules[group] for group in paths.GROUPS}),
        "protected": paths.protected_gate(names, rules["protected"], author, approved),
        "same_files": others, "landed": vars(there),
        "pushed_at": gitio.git(repo, "log", "-1", "--format=%cI", mine["head"]),
    }
