"""stage: land the pull requests that are ready on the base branch, one at a time."""
from .. import (CmemError, cli, config, gh, gitio, incidents, landing, modes, records, restack, stacks,
                staging, steps)


def register(subparsers):
    parser = subparsers.add_parser("stage", help="land ready pull requests on the staging branch")
    parser.add_argument("--dry-run", action="store_true",
                        help="list what would land and why each other pull request would not; change nothing")
    parser.set_defaults(func=run)


def _name(facts: dict) -> str:
    return f"#{facts['number']} {facts['title']}"


def _said(refused: gh.GhError) -> str:
    """The first line of what gh printed when it refused. A gh that is not there is no refusal."""
    if refused.missing:
        raise refused
    return (refused.stderr.strip().splitlines() or [str(refused)])[0]


def walk(looked: list[dict], cfg, repo, act=None) -> list[dict]:
    """Each open PR as {"facts", "parent", "reasons", "landed", "retarget"}, in the order they land: a PR
    comes after the one it is stacked on. No reasons means ready. A PR that cannot land holds up only
    its own stack.

    With act (a real run) a ready PR is moved to the base when it has to be and landed before whatever
    is stacked on it is judged. Without it nothing is changed, and retarget says the move would come first.
    """
    decided = {}
    for entry in stacks.order(looked):
        facts, parent, retarget = entry["facts"], entry["parent"], False
        if staging.PARKED in {label.lower() for label in facts["labels"]}:
            facts["parked"] = staging.parked_why(repo, facts["number"])
        if entry["loop"]:
            reasons = [f"is stacked in a loop with #{parent}, so it can never reach {cfg.base}"]
        elif parent is None:
            retarget = cfg.stage.retarget and cfg.base != cfg.production and facts["base"] == cfg.production
            reasons = staging.why_not(facts, facts["base"] if retarget else cfg.base)
        else:  # judged against the branch it targets now; it is moved to the base once the parent landed
            retarget, reasons = True, staging.why_not(facts, facts["base"])
            held = decided[parent]["reasons"]
            if held:
                reasons.append(f"is stacked on #{parent}, which would not land ({held[0]})")
        if act and retarget and not reasons:
            facts, reasons = act.retarget(facts)
            if not reasons and parent is not None:
                reasons = act.restack(facts, decided[parent]["facts"])
            if not reasons:
                reasons = staging.why_not(facts, cfg.base)
                reasons = [f"was retargeted to {cfg.base}"] + reasons if reasons else []
        landed = False
        if act and not reasons:
            reasons = act.land(facts)
            landed = not reasons
        decided[facts["number"]] = {"facts": facts, "parent": parent, "reasons": reasons, "landed": landed,
                                    "retarget": retarget}
    return list(decided.values())


class _Run:
    """What a real run does to one ready PR: move it to the base, land it, write it down."""

    def __init__(self, args, found: dict, trust):
        self.args, self.found, self.trust = args, found, trust

    def retarget(self, facts: dict) -> tuple[dict, list[str]]:
        """Point the PR at the base and read it again: GitHub works out afresh whether it can be merged.
        Its head is the same commit, so its checks and its review still stand."""
        cfg, slug, number = self.args.config, self.args.slug, facts["number"]
        if self.found["incident"]:
            return facts, [f"not tried: the run stopped at the incident on #{self.found['incident']['number']}"]
        with steps.step(self.args, f"retarget #{number}") as step:
            try:
                gh.run(["pr", "edit", gh._pr(number), "--repo", gh._repo(slug), "--base",
                        gh._branch(cfg.base, "the base branch")])
            except gh.GhError as refused:
                step.skip(_said(refused))
                return facts, [f"GitHub refused to retarget it to {cfg.base}: {_said(refused)}"]
            self.found["retargeted"].append(number)
            again = staging.look(slug, gh.pr_view(slug, number, staging.PR_FIELDS), self.trust)
        return {**again, **{key: facts[key] for key in ("parked",) if key in facts}}, []

    def restack(self, facts: dict, parent: dict) -> list[str]:
        """Put a PR on the base when a squash or a rebase rewrote the commits of the one under it. That
        gives it a new head, so it lands in a later run, once its checks and its review are green there."""
        cfg, repo = self.args.config, self.args.repo
        if facts["fork"] or not restack.needed(repo, parent["sha"], f"origin/{cfg.base}"):
            return []
        with steps.step(self.args, f"restack #{facts['number']}") as step:
            new, why = restack.onto(repo, facts, parent, cfg.base)
            if not new:
                step.skip(why)
                return [why]
            self.found["restacked"].append({"number": facts["number"], "head": new})
        return [f"was restacked on {cfg.base} as {new[:8]} after #{parent['number']} landed: it lands once its "
                "checks and its review are green on that head"]

    def land(self, facts: dict) -> list[str]:
        """Merge one ready PR and record it. Returns why it did not land; an empty list means it did."""
        args, found = self.args, self.found
        if found["incident"]:
            return [f"not tried: the run stopped at the incident on #{found['incident']['number']}"]
        cfg, slug, number = args.config, args.slug, facts["number"]
        with steps.step(args, f"land #{number}") as step:
            try:
                landing.merge(slug, facts, cfg.merge.method, cfg.merge.subject)
            except gh.GhError as refused:
                step.skip(_said(refused))
                return [f"GitHub refused the merge: {_said(refused)}"]
            commit = landing.landed_commit(slug, number)
            if not commit:
                step.skip("not merged yet")
                return ["GitHub took the merge but has not done it yet (a merge queue or auto-merge)"]
            gitio.fetch(args.repo, "origin", f"+refs/heads/{cfg.base}:refs/remotes/origin/{cfg.base}")
            if not gitio.is_ancestor(args.repo, commit, f"origin/{cfg.base}"):
                raise CmemError(f"GitHub says #{number} merged as {commit}, but origin/{cfg.base} does not hold it")
            lost = landing.credit(args.repo, slug, facts, cfg.merge.method, commit)
            if lost:  # it is on the base and cannot be taken back: write it down and stop the run
                records.add_pr_action(slug, number, facts["sha"], "incident",
                                      note=incidents.note(cfg.base, commit, lost))
                found["incident"] = {"number": number, "commit": commit, "reason": lost}
                step.fail(lost)
                said = incidents.comment(cfg.base, commit, lost)
            else:
                records.add_pr_action(slug, number, facts["sha"], "landed", note=f"landed on {cfg.base} as {commit}")
                said = landing.comment(cfg.base, cfg.production, commit)
            found["landed"].append({**{key: facts[key] for key in ("number", "title", "author", "sha", "url")},
                                    "commit": commit})
            try:
                gh.pr_comment(slug, number, said)
            except gh.GhError as failed:
                found["warnings"].append(f"#{number} landed, but the comment could not be posted: {failed}")
        return []


def survey(args, landing_now: bool) -> dict:
    """Every open PR read once, then sorted into ready, landed and skipped. Without landing_now (a dry
    run, or a run held by an open incident) nothing is changed."""
    cfg = args.config
    trust = staging.Trust(args.slug, cfg.review.trusted_reviewers)
    with steps.step(args, "read"):
        prs = sorted(gh.pr_list(args.slug, fields=staging.PR_FIELDS), key=lambda pr: pr.get("number", 0))
        looked = [staging.look(args.slug, pr, trust) for pr in prs]
    found = {"repo": args.slug, "base": cfg.base, "production": cfg.production, "dry_run": bool(args.dry_run),
             "open": len(looked), "ready": [], "landed": [], "skipped": [], "needs_review": [],
             "waiting_approval": [], "warnings": [], "incident": None, "retargeted": [],
             "restacked": []}
    for decided in walk(looked, cfg, args.slug, _Run(args, found, trust) if landing_now else None):
        facts, reasons = decided["facts"], decided["reasons"]
        entry = {key: facts[key] for key in ("number", "title", "author", "sha", "base", "head", "url")}
        if reasons:
            found["skipped"].append({**entry, "reasons": reasons})
        elif not decided["landed"]:
            found["ready"].append({**entry, "after": decided["parent"], "retarget": decided["retarget"]})
        labels = {label.lower() for label in facts["labels"]}
        if not facts["draft"] and staging.PARKED not in labels and facts["review"]["state"] is None:
            found["needs_review"].append(facts["number"])  # stage asks no model: it says who is waiting for one
        if facts["checks"] and facts["checks"]["waiting"]:
            found["waiting_approval"].append({"number": facts["number"], "checks": facts["checks"]["waiting"]})
    found["needs_review"].sort()
    return found


def render(found: dict) -> str:
    lines = [f"{found['repo']}: {found['open']} open pull request(s), base {found['base']}"]
    lines += [f"would land  {_name(pr)} ({pr['author']}, {pr['sha'][:8]})" + (f" after #{pr['after']}" if pr["after"] else "")
              + (f", once it is retargeted to {found['base']}" if pr["retarget"] else "") for pr in found["ready"]]
    lines += [f"landed      {_name(pr)} ({pr['author']}, {pr['sha'][:8]}) as {pr['commit'][:8]}" for pr in found["landed"]]
    lines += [f"restacked   #{pr['number']} on {found['base']} as {pr['head'][:8]}" for pr in found["restacked"]]
    lines += [f"skipped     {_name(pr)}: {'; '.join(pr['reasons'])}" for pr in found["skipped"]]
    if found["needs_review"]:
        lines.append("waiting for a review (stage reviews nothing itself): "
                     + ", ".join(f"#{number}" for number in found["needs_review"]))
    for entry in found["waiting_approval"]:
        lines.append(f"#{entry['number']} has check runs a maintainer must approve on GitHub: "
                     + ", ".join(entry["checks"]))
    lines += [f"closed the incident on #{entry['number']}: {entry['why']}" for entry in found["closed_incidents"]]
    lines += [f"open incident on #{entry['number']}: {entry['reason']}" for entry in found["incidents"]]
    if found["incidents"] and not found["dry_run"]:
        lines.append(f"nothing was landed: {len(found['incidents'])} open incident(s). The next run looks again.")
    if found["incident"]:
        lines.append(f"INCIDENT    #{found['incident']['number']}: {found['incident']['reason']}. The run stopped here.")
    return "\n".join(lines + [f"warning: {warning}" for warning in found["warnings"]])


def run(args) -> int:
    if not args.slug:
        raise CmemError("stage needs a repo whose origin is on GitHub (owner/name)", exit_code=2)
    if not args.dry_run:  # stage exists to change the base branch: without the right to, nothing is read either
        modes.require_full(args.slug, config.actor(), "stage")
        with steps.step(args, "incidents"):
            still, closed = incidents.recheck(args.repo, args.slug, args.config)
    else:
        still, closed = incidents.listed(args.slug), []
    found = survey(args, landing_now=not args.dry_run and not still)
    found.update(incidents=still, closed_incidents=closed)
    args.detail.update({key: [pr["number"] for pr in found[key]] for key in ("ready", "landed", "skipped")})
    args.detail["incidents"] = [entry["number"] for entry in still] + ([found["incident"]["number"]] if found["incident"] else [])
    cli.emit(args, found, render(found))
    return 1 if found["incident"] or (still and not args.dry_run) else 0
