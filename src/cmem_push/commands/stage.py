"""stage: land the pull requests that are ready on the base branch, one at a time."""
from .. import CmemError, cli, config, gh, gitio, landing, modes, records, stacks, staging, steps


def register(subparsers):
    parser = subparsers.add_parser("stage", help="land ready pull requests on the staging branch")
    parser.add_argument("--dry-run", action="store_true",
                        help="list what would land and why each other pull request would not; change nothing")
    parser.set_defaults(func=run)


def _name(facts: dict) -> str:
    return f"#{facts['number']} {facts['title']}"


def walk(looked: list[dict], cfg, repo, land=None) -> list[dict]:
    """Each open PR as {"facts", "parent", "reasons", "landed"}, in the order they land: a PR comes after
    the one it is stacked on. No reasons means ready. A PR that cannot land holds up only its own stack.

    With land (a real run) a ready PR is landed before whatever is stacked on it is judged. land(facts)
    returns the reasons it did not land after all, and an empty list when it is on the base.
    """
    decided = {}
    for entry in stacks.order(looked):
        facts, parent = entry["facts"], entry["parent"]
        if staging.PARKED in {label.lower() for label in facts["labels"]}:
            facts["parked"] = staging.parked_why(repo, facts["number"])
        if entry["loop"]:
            reasons = [f"is stacked in a loop with #{parent}, so it can never reach {cfg.base}"]
        elif parent is None:
            reasons = staging.why_not(facts, cfg.base)
        elif decided[parent]["landed"]:
            reasons = [f"is stacked on #{parent}, which landed in this run: this build cannot retarget it "
                       f"to {cfg.base} yet"]
        else:  # judged against the branch it targets now; it is retargeted to the base once the parent landed
            reasons = staging.why_not(facts, facts["base"])
            held = decided[parent]["reasons"]
            if held:
                reasons.append(f"is stacked on #{parent}, which would not land ({held[0]})")
        landed = False
        if land and not reasons:
            reasons = land(facts)
            landed = not reasons
        decided[facts["number"]] = {"facts": facts, "parent": parent, "reasons": reasons, "landed": landed}
    return list(decided.values())


def _land(args, found: dict, facts: dict) -> list[str]:
    """Merge one ready PR and record it. Returns why it did not land; an empty list means it did."""
    cfg, slug, number = args.config, args.slug, facts["number"]
    with steps.step(args, f"land #{number}") as step:
        try:
            landing.merge(slug, facts, cfg.merge.method, cfg.merge.subject)
        except gh.GhError as refused:
            if refused.missing:
                raise
            said = (refused.stderr.strip().splitlines() or [str(refused)])[0]
            step.skip(said)
            return [f"GitHub refused the merge: {said}"]
        commit = landing.landed_commit(slug, number)
        if not commit:
            step.skip("not merged yet")
            return ["GitHub took the merge but has not done it yet (a merge queue or auto-merge)"]
        gitio.fetch(args.repo, "origin", f"+refs/heads/{cfg.base}:refs/remotes/origin/{cfg.base}")
        if not gitio.is_ancestor(args.repo, commit, f"origin/{cfg.base}"):
            raise CmemError(f"GitHub says #{number} merged as {commit}, but origin/{cfg.base} does not hold it")
        records.add_pr_action(slug, number, facts["sha"], "landed", note=f"landed on {cfg.base} as {commit}")
        found["landed"].append({**{key: facts[key] for key in ("number", "title", "author", "sha", "url")},
                                "commit": commit})
        try:
            gh.pr_comment(slug, number, landing.comment(cfg.base, cfg.production, commit))
        except gh.GhError as failed:
            found["warnings"].append(f"#{number} landed, but the comment could not be posted: {failed}")
    return []


def survey(args) -> dict:
    """Every open PR read once, then sorted into ready, landed and skipped. A dry run changes nothing."""
    cfg = args.config
    trust = staging.Trust(args.slug, cfg.review.trusted_reviewers)
    with steps.step(args, "read"):
        prs = sorted(gh.pr_list(args.slug, fields=staging.PR_FIELDS), key=lambda pr: pr.get("number", 0))
        looked = [staging.look(args.slug, pr, trust) for pr in prs]
    found = {"repo": args.slug, "base": cfg.base, "production": cfg.production, "dry_run": bool(args.dry_run),
             "open": len(looked), "ready": [], "landed": [], "skipped": [], "needs_review": [],
             "waiting_approval": [], "warnings": []}
    land = None if args.dry_run else (lambda facts: _land(args, found, facts))
    for decided in walk(looked, cfg, args.slug, land):
        facts, reasons = decided["facts"], decided["reasons"]
        entry = {key: facts[key] for key in ("number", "title", "author", "sha", "base", "head", "url")}
        if reasons:
            found["skipped"].append({**entry, "reasons": reasons})
        elif not decided["landed"]:
            found["ready"].append({**entry, "after": decided["parent"]})
        labels = {label.lower() for label in facts["labels"]}
        if not facts["draft"] and staging.PARKED not in labels and facts["review"]["state"] is None:
            found["needs_review"].append(facts["number"])  # stage asks no model: it says who is waiting for one
        if facts["checks"] and facts["checks"]["waiting"]:
            found["waiting_approval"].append({"number": facts["number"], "checks": facts["checks"]["waiting"]})
    found["needs_review"].sort()
    return found


def render(found: dict) -> str:
    lines = [f"{found['repo']}: {found['open']} open pull request(s), base {found['base']}"]
    lines += [f"would land  {_name(pr)} ({pr['author']}, {pr['sha'][:8]})"
              + (f" after #{pr['after']}, once it is retargeted to {found['base']}" if pr["after"] else "")
              for pr in found["ready"]]
    lines += [f"landed      {_name(pr)} ({pr['author']}, {pr['sha'][:8]}) as {pr['commit'][:8]}" for pr in found["landed"]]
    lines += [f"skipped     {_name(pr)}: {'; '.join(pr['reasons'])}" for pr in found["skipped"]]
    if found["needs_review"]:
        lines.append("waiting for a review (stage reviews nothing itself): "
                     + ", ".join(f"#{number}" for number in found["needs_review"]))
    for entry in found["waiting_approval"]:
        lines.append(f"#{entry['number']} has check runs a maintainer must approve on GitHub: "
                     + ", ".join(entry["checks"]))
    return "\n".join(lines + [f"warning: {warning}" for warning in found["warnings"]])


def run(args) -> int:
    if not args.slug:
        raise CmemError("stage needs a repo whose origin is on GitHub (owner/name)", exit_code=2)
    if not args.dry_run:  # stage exists to change the base branch: without the right to, nothing is read either
        modes.require_full(args.slug, config.actor(), "stage")
    found = survey(args)
    args.detail.update({key: [pr["number"] for pr in found[key]] for key in ("ready", "landed", "skipped")})
    cli.emit(args, found, render(found))
    return 0
