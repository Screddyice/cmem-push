"""The version 2 rules a pull request has to pass before stage lands it, each one a script can check:
the triage verdict, the path rules, and with one branch the preflight status."""
from . import gitio, landing, paths, records

KEEPS = ("triaged", "finished", "skipped", "incident")  # rows that leave the state the row before them gave


def triage(slug, cfg, facts: dict) -> list[str]:
    """With the repo's own triage.verdicts, only a PR whose last triage verdict says land may land.
    With the defaults no verdict is asked for."""
    if not cfg.own_verdicts:
        return []
    rows = [row for row in records.pr_actions(slug, "triaged") if row["pr"] == facts["number"]]
    if not rows:
        return ["has no triage verdict, and this repo lands only what triage says to land: run cmem-push triage"]
    name = rows[-1]["verdict"]
    verdict = cfg.triage.verdicts.get(name)
    if verdict is None:
        return [f"its last triage verdict is {name}, which this repo's triage.verdicts no longer names"]
    return [] if verdict["next"] == "land" else [f"its last triage verdict is {name} (next: {verdict['next']}), "
                                                  "not one that lands"]


def _fetch(repo, facts: dict) -> str:
    """Bring the PR's head and the branch in facts["base"] here. Returns why its head cannot be used, or ""."""
    moved = landing.fetch_head(repo, facts)
    if not moved:
        gitio.fetch(repo, "origin", f"+refs/heads/{facts['base']}:refs/remotes/origin/{facts['base']}")
    return moved


def conflict(repo, facts: dict) -> list[str]:
    """Why the PR does not merge into the branch in facts["base"], asked of git. GitHub only answers for the
    branch a PR targets now, so this is for one that is still to be moved there."""
    moved = _fetch(repo, facts)
    if moved:
        return [moved]
    tried = gitio.run(repo, "merge-tree", "--write-tree", f"origin/{facts['base']}", facts["sha"])
    if tried.code == 1:
        return [f"conflicts with {facts['base']}: left for resolve"]
    if not tried.ok:
        raise gitio.GitError("git not found" if tried.missing else f"git merge-tree failed: {tried.err.strip()}")
    return []


def changed(repo, facts: dict) -> tuple[list[str], str]:
    """(the files the PR changes against the branch in facts["base"], "") or ([], why they cannot be read)."""
    moved = _fetch(repo, facts)
    if moved:
        return [], moved
    start = gitio.merge_base(repo, f"origin/{facts['base']}", facts["sha"])
    return gitio.diff_names(repo, start, facts["sha"]), ""


def approval(slug, number) -> dict | None:
    """The row that approved the PR, when that is the last row that gives it a state. It counts only for
    the commit it was given on: compare its sha."""
    gave = [row for row in records.pr_actions(slug) if row["pr"] == number and row["action"] not in KEEPS]
    return gave[-1] if gave and gave[-1]["action"] == "approved" else None


def paths_rules(repo, slug, cfg, facts: dict) -> list[str]:
    """paths.forbidden, paths.protected and, in a repo with one branch, the preflight status for a
    change to database.watch. The PR's head is fetched only when one of these is set."""
    one_branch = cfg.base == cfg.production
    if not (cfg.paths.forbidden or cfg.paths.protected or (one_branch and cfg.database.watch)):
        return []
    names, moved = changed(repo, facts)
    if moved:
        return [moved]
    reasons, given = paths.forbidden_gate(names, cfg.paths.forbidden), approval(slug, facts["number"])
    refused = paths.protected_gate(names, cfg.paths.protected, facts["author"],
                                   approved=given is not None and given["sha"] == facts["sha"])
    if refused and given:
        refused.append(f"its approval was given on {(given['sha'] or '')[:8] or 'no named commit'}, "
                       f"not on its head {facts['sha'][:8]}: an owner has to approve it again")
    reasons += refused
    watched = [name for name in names if paths.matches(name, cfg.database.watch, "database.watch")] if one_branch else []
    if watched:
        hint = f": run cmem-push preflight --pr {facts['number']}" if facts["preflight"]["state"] is None else ""
        reasons += [f"changes what the database watches ({', '.join(watched)}) and "
                    + (f"has {why}" if why.startswith("no ") else why) + hint for why in facts["preflight"]["reasons"]]
    return reasons


def check(repo, slug, cfg, facts: dict) -> list[str]:
    """Every reason these rules give, so one that can be put right does not hide one that cannot."""
    return triage(slug, cfg, facts) + paths_rules(repo, slug, cfg, facts)
