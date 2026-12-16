"""Landing one ready pull request: the merge, pinned to the head that was checked, and what is said after."""
import re
import string

from . import CmemError, gh, gitio

_NAMES = ("title", "number", "author")


def subject(template: str, facts: dict) -> str:
    """merge.subject filled in for a squash commit. It may name {title}, {number} and {author}; empty
    keeps GitHub's own title."""
    try:
        named = [name for _, name, _, _ in string.Formatter().parse(template) if name is not None]
    except ValueError as exc:
        raise CmemError(f'"merge.subject" is not a usable title format: {exc}', exit_code=2) from None
    unknown = [name for name in named if name not in _NAMES]
    if unknown:
        raise CmemError(f'"merge.subject" may use {{title}}, {{number}} and {{author}}, not {{{unknown[0]}}}',
                        exit_code=2)
    return template.format(**{name: facts[name] for name in _NAMES})


def merge(slug, facts: dict, method: str, template: str = "") -> None:
    """Merge the PR while its head is still the commit that was checked. Never with an admin bypass:
    what GitHub refuses stays unmerged and the caller reports why."""
    title = subject(template, facts) if method == "squash" else ""
    if not title:
        return gh.pr_merge(slug, facts["number"], facts["sha"], method)
    if not re.fullmatch(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}", str(facts["sha"])):
        raise gh.GhError(f"refusing to merge at {facts['sha']!r}: not a full commit id")
    gh.run(["pr", "merge", gh._pr(facts["number"]), "--repo", gh._repo(slug), "--squash",
            "--match-head-commit", facts["sha"], "--subject", gh._title(title)])


def refused(said: str) -> str:
    """Why GitHub did not merge, from the first line gh printed. The token a workflow gets may not write
    workflow files, and no setting in the workflow can allow it, so that refusal is named for what it is."""
    if re.search(r"create or update workflow\b.*\bwithout\b.*\bworkflows?\b", said, re.I):
        return ("it changes workflow files, and GitHub does not let the token this run uses merge that: a person has "
                f"to merge it, or the run needs a token that may write workflows (GitHub said: {said})")
    return f"GitHub refused the merge: {said}"


def landed_commit(slug, number):
    """The commit the PR became on its base, or None while GitHub has not merged it (a merge queue or
    auto-merge takes the request and merges later)."""
    found = gh.pr_view(slug, number, "state,mergeCommit")
    with gh._shape("the merged pull request"):
        if found["state"] != "MERGED":
            return None
        return gh._text((found["mergeCommit"] or {}).get("oid"), "the merge commit")


def comment(base: str, production: str, commit: str) -> str:
    """What is posted on a landed PR. Landing is not shipping, so it says where the change is and when
    it reaches users, and nothing more."""
    if base == production:
        return f"Landed on `{base}` as {commit[:8]} by `cmem-push stage`."
    return (f"Landed as {commit[:8]} by `cmem-push stage`. This change is on staging (`{base}`) now. "
            f"It reaches users at the next promotion to `{production}`.")


def fetch_head(repo, facts: dict) -> str:
    """Bring the PR's head into refs/cmem-push/pr/<number> without checking it out. GitHub keeps
    refs/pull/<number>/head for every PR, a fork's too. Returns "" when that is the commit that was
    checked, else the reason it is not."""
    ref = f"refs/cmem-push/pr/{int(facts['number'])}"
    gitio.fetch(repo, "origin", f"+refs/pull/{int(facts['number'])}/head:{ref}")
    now = gitio.head_sha(repo, ref)
    return "" if now == facts["sha"] else f"its head moved to {now[:8]} after it was checked"


def _authors(repo, *revs) -> list[tuple[str, str]]:
    """(name, email) of each listed commit, oldest first."""
    listed = gitio.git(repo, "log", "--reverse", "--format=%an%x00%ae", *revs)
    return [tuple(line.split("\0", 1)) for line in listed.splitlines()]


def _same(one: str, other: str) -> bool:
    """One GitHub account? gh writes a bot that opened a PR as app/name, and a commit names it name[bot]."""
    one, other = (f"{name[4:]}[bot]" if name.startswith("app/") else name for name in (one.lower(), other.lower()))
    return one == other


def credit(repo, slug, facts: dict, method: str, commit: str) -> str:
    """Did the contributor keep the credit for what landed as commit? "" when they did, else what is
    wrong. What is compared depends on the merge method: a merge commit must have the checked head as
    its second parent, a squash commit must be credited to the PR's author, and each rebased commit
    must have the author of the commit it came from."""
    head = facts["sha"]
    if method == "merge":
        parents = gitio.git(repo, "rev-list", "--parents", "-n", "1", commit).split()[1:]
        if len(parents) < 2:
            return f"{commit[:8]} is not a merge commit, so the commits of the checked head {head[:8]} did not land unchanged"
        return "" if parents[1] == head else f"{commit[:8]} merged {parents[1][:8]}, not the checked head {head[:8]}"
    if method == "squash":
        found = gh.api(f"repos/{gh._repo(slug)}/commits/{commit}")
        with gh._shape("the landed commit"):
            login = (found["author"] or {}).get("login") or ""
        if login and _same(login, str(facts["author"])):
            return ""
        return f"the squash commit {commit[:8]} is credited to {login or 'no GitHub account'}, not to {facts['author']}"
    if not gitio.ref_exists(repo, head):
        moved = fetch_head(repo, facts)
        if moved:
            raise CmemError(f"cannot check who is credited for #{facts['number']}: {moved}")
    if gitio.is_ancestor(repo, head, commit):
        return ""  # the commits themselves are on the base
    theirs = _authors(repo, "--no-merges", head, f"^{commit}")
    landed = _authors(repo, "--first-parent", "-n", str(len(theirs)), commit)
    for at, (was, now) in enumerate(zip(theirs, landed + [("nobody", "")] * len(theirs)), 1):
        if was != now:
            show = (lambda who: who[0]) if was[0] != now[0] else (lambda who: f"{who[0]} <{who[1]}>")
            return (f"commit {at} of {len(theirs)} landed with the author {show(now)}, but the pull request's "
                    f"commit was by {show(was)}")
    return ""
