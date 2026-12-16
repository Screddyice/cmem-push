"""Landing one ready pull request: the merge, pinned to the head that was checked, and what is said after."""
import re
import string

from . import CmemError, gh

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
