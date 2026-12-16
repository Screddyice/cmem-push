"""What promote reads and checks before production moves: the two pinned commits, and every reason
the staging commit may not go."""
import re

from . import decision, gh, gitio, ledger, paths, records, staging, workflows


def pin(repo, cfg) -> tuple[str, str]:
    """(the staging commit, the production commit) as the remote has them now. Everything after this
    is about these two commits, not about branch names that can move."""
    gitio.fetch(repo, "origin", *(f"+refs/heads/{name}:refs/remotes/origin/{name}" for name in (cfg.base, cfg.production)))
    return gitio.head_sha(repo, f"origin/{cfg.base}"), gitio.head_sha(repo, f"origin/{cfg.production}")


def count(repo, since: str, upto: str) -> int:
    """How many commits upto has that since does not."""
    return int(gitio.git(repo, "rev-list", "--count", f"{since}..{upto}"))


_CLOSES = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?):?\s+#(\d+)", re.I)


def cargo(repo, slug, since: str, upto: str) -> tuple[dict, list[str]]:
    """What a promotion takes along: the paths each merged pull request changed, by its number, and the
    commits on the branch that came from none."""
    changed, loose = {}, []
    for sha in gitio.git(repo, "rev-list", "--reverse", "--first-parent", f"{since}..{upto}").split():
        number = staging.pr_of(slug, sha)
        if number is None:
            loose.append(sha)
        else:
            changed.setdefault(number, set()).update(gitio.diff_names(repo, f"{sha}^1", sha))
    return changed, loose


def ignored(cfg) -> list[str]:
    """The globs a shared file is not looked for in: promote.overlap_ignore (README.md, which every PR
    updates) and paths.generated (rebuilt, not written by hand)."""
    generated = [entry if isinstance(entry, str) else entry["glob"] for entry in cfg.paths.generated]
    return [*cfg.promote.overlap_ignore, *generated]


def overlap(changed: dict, ignore=()) -> dict[str, list[int]]:
    """The paths more than one of these pull requests changed, each with their numbers, leaving out the
    paths that match a glob in ignore (a glob, or an entry with a "glob")."""
    globs = [entry if isinstance(entry, str) else entry["glob"] for entry in ignore]
    by_path = {}
    for number, names in changed.items():
        for path in names:
            if not (globs and paths.matches(path, globs, "promote.overlap_ignore")):
                by_path.setdefault(path, []).append(number)
    return {path: sorted(numbers) for path, numbers in sorted(by_path.items()) if len(numbers) > 1}


def combined(slug, candidate: str, shared: dict, trust) -> tuple[list[str], str]:
    """Why these pull requests may not go together yet, and what the status says when they may. Each was reviewed alone, so
    when two changed the same file somebody has to have reviewed the sum: cmem-push/integration on the staging
    commit. What a success says names the known findings the release carries."""
    if not shared:
        return [], ""
    status = staging.status_on(slug, candidate, staging.INTEGRATION, trust)
    path, numbers = next(iter(shared.items()))
    who = " and ".join(f"#{number}" for number in numbers) + (" both" if len(numbers) == 2 else " all")
    more = f" and {len(shared) - 1} more shared file{'s' * (len(shared) > 2)}" if len(shared) > 1 else ""
    return [f"{who} changed {path}{more}, so staging needs a combined review (cmem-push preflight --review): {reason}"
            for reason in status["reasons"]], "" if status["reasons"] else status["description"]


def issues(slug, numbers) -> list[dict]:
    """The issues these pull requests named, with their state now. GitHub links an issue only for a pull
    request into the default branch, so the closing words in the description are read too."""
    named = {}
    for number in numbers:
        pr = gh.pr_view(slug, number, "body,closingIssuesReferences")
        with gh._shape("the issues of a pull request"):
            linked = [issue["number"] for issue in pr["closingIssuesReferences"] or []]
        for issue in linked + [int(hit) for hit in _CLOSES.findall(pr.get("body") or "")]:
            named.setdefault(issue, number)
    found = []
    for issue, number in named.items():
        answer = gh.api(f"repos/{gh._repo(slug)}/issues/{issue}")
        with gh._shape("an issue"):
            found.append({"number": issue, "pr": number, "state": answer["state"]})
    return found


def why_not(repo, slug, cfg, candidate: str, production: str, trust) -> list[str]:
    """Every reason the staging commit may not go to production, before preflight is asked."""
    ahead = count(repo, candidate, production)
    if ahead:  # production is not an ancestor: moving it would drop these, so nothing else matters yet
        return [f"{cfg.production} has {ahead} commit{'s' * (ahead > 1)} {cfg.base} does not: bring "
                f"{'them' if ahead > 1 else 'it'} into {cfg.base} first"]
    reasons = [f"open incident on #{row['pr']}: {row['note']}" for row in records.open_incidents(slug)]
    statuses = gh.statuses(slug, candidate)
    said = decision.ask([decision.about_status(candidate, statuses, staging.STAGING, trust),
                         decision.about_checks(candidate, workflows.checks_of_code(slug, candidate), statuses)])
    return reasons + [reason for answer in said for reason in answer["reasons"]]


def commands(cfg) -> list[tuple[str, str]]:
    """What runs once production has moved, by its config key and in order. promote.after is last, so it
    only runs when the deploy and its smoke check passed."""
    named = (("deploy.production", cfg.deploy.production), ("deploy.smoke.production", cfg.deploy.smoke.production),
             ("promote.after", cfg.promote.after))
    return [(name, command) for name, command in named if command.strip()]


def unfinished(slug, sha: str) -> bool:
    """Whether the last promotion to sha on this machine moved production and then did not get through its
    commands. A machine with an empty ledger cannot know."""
    for past in ledger.recent_runs(100, command="promote", repo=slug):
        deployed = past["detail"].get("deployed") or {}
        if deployed.get("sha") == sha:
            return not deployed["ok"]
    return False


def moved(repo, cfg, candidate: str, production: str) -> list[str]:
    """Why the promotion must stop because a branch is no longer where it was pinned."""
    now_candidate, now_production = pin(repo, cfg)
    return [f"{name} moved from {was[:8]} to {now[:8]} while it was being checked: nothing was promoted, and the "
            "next run checks the new commit"
            for name, was, now in ((cfg.base, candidate, now_candidate), (cfg.production, production, now_production))
            if was != now]
