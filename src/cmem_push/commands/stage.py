"""stage: land the pull requests that are ready on the base branch, one at a time."""
from .. import (CmemError, cli, config, gh, gitio, incidents, landing, modes, records, restack, rules,
                stacks, staged, staging, steps, trial, workflows)


def register(subparsers):
    parser = subparsers.add_parser("stage", help="land ready pull requests on the staging branch")
    parser.add_argument("--dry-run", action="store_true",
                        help="list what would land and why each other pull request would not; change nothing")
    parser.add_argument("--close-incident", type=int, metavar="PR",
                        help="close the open incident on this pull request (an admin, with --why) and do nothing else")
    parser.add_argument("--why", default="", help="with --close-incident: why it is closed; kept in the ledger")
    parser.set_defaults(func=run)


def _name(facts: dict) -> str:
    return f"#{facts['number']} {facts['title']}"


def _said(refused: gh.GhError) -> str:
    """The first line of what gh printed when it refused. A gh that is not there is no refusal."""
    if refused.missing:
        raise refused
    return (refused.stderr.strip().splitlines() or [str(refused)])[0]


def walk(looked: list[dict], args, act=None) -> list[dict]:
    """Each open PR as {"facts", "parent", "reasons", "landed", "retarget"}, in the order they land: a PR
    comes after the one it is stacked on. No reasons means ready. A PR that cannot land holds up only
    its own stack. One that GitHub's facts would let through is then held to the version 2 rules.

    With act (a real run) a ready PR is moved to the base when it has to be and landed before whatever
    is stacked on it is judged. Without it nothing is changed, and retarget says the move would come first.

    A PR opened against production is judged as it will be once it is moved: by what it changes against the
    base, and by whether it conflicts there. What holds it only against production does not count. After any
    move what depends on the base is read again.
    """
    cfg, repo = args.config, args.slug
    decided, order, asked = {}, stacks.order(looked), []
    for entry in order:
        facts, stacked = entry["facts"], entry["parent"] is not None
        if staging.PARKED in {label.lower() for label in facts["labels"]}:
            facts["parked"] = staging.parked_why(repo, facts["number"])
        entry["retarget"] = not entry["loop"] and (stacked or (
            cfg.stage.retarget and cfg.base != cfg.production and facts["base"] == cfg.production))
        # GitHub's word on a conflict is about production, so it is left out here and settled below
        as_moved = {"base": cfg.base, "mergeable": "MERGEABLE"} if entry["retarget"] and not stacked else {}
        # a stacked one is judged against the branch under it, which lands first; a loop never lands
        asked.append(({**facts, **as_moved}, facts["base"] if stacked else cfg.base))
    for entry, (judged, _), reasons in zip(order, asked, staging.judge(asked)):
        facts, parent, retarget = entry["facts"], entry["parent"], entry["retarget"]
        facts.update({key: judged[key] for key in ("checks", "review", "preflight")})
        if entry["loop"]:
            reasons = [f"is stacked in a loop with #{parent}, so it can never reach {cfg.base}"]
        elif parent is not None and decided[parent]["reasons"]:
            reasons.append(f"is stacked on #{parent}, which would not land ({decided[parent]['reasons'][0]})")
        # When GitHub can merge it into production, a real run leaves a conflict with the base to GitHub's
        # answer after the move: resolve works on the base the PR has, so it only sees the conflict there.
        if retarget and parent is None and not reasons and not (act and facts["mergeable"] == "MERGEABLE"):
            reasons = rules.conflict(args.repo, judged)
        if not entry["loop"] and not reasons:
            reasons = rules.check(args.repo, args.slug, cfg, judged)
        if act and retarget and not reasons:
            facts, reasons = act.retarget(facts)
            if not reasons:  # it was read again, so it is judged again
                (held,) = staging.judge([(facts, cfg.base)])
                reasons = act.restack(facts, decided[parent]["facts"]) if parent is not None else []
                held = held or ([] if reasons else rules.check(args.repo, args.slug, cfg, facts))
                reasons = reasons or ([f"was retargeted to {cfg.base}"] + held if held else [])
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

    def _read_back(self, facts: dict) -> tuple[str, str, bool]:
        """(the commit the PR became, what is wrong with it, whether that could be checked at all). An
        empty commit with nothing wrong: GitHub has not merged it yet."""
        cfg, repo, commit = self.args.config, self.args.repo, ""
        try:
            commit = landing.landed_commit(self.args.slug, facts["number"]) or ""
            if not commit:
                return "", "", True
            gitio.fetch(repo, "origin", f"+refs/heads/{cfg.base}:refs/remotes/origin/{cfg.base}")
            if not gitio.is_ancestor(repo, commit, f"origin/{cfg.base}"):
                raise CmemError(f"GitHub says it merged as {commit}, but origin/{cfg.base} does not hold it")
            return commit, landing.credit(repo, self.args.slug, facts, cfg.merge.method, commit), True
        except CmemError as failed:
            return commit, f"what landed could not be checked: {failed}", False

    def land(self, facts: dict) -> list[str]:
        """Merge one ready PR and record it. Returns why it did not land; an empty list means it did."""
        args, found = self.args, self.found
        if found["incident"]:
            return [f"not tried: the run stopped at the incident on #{found['incident']['number']}"]
        cfg, slug, number = args.config, args.slug, facts["number"]
        with steps.step(args, f"land #{number}") as step:
            held = trial.check(args.repo, slug, cfg, facts, cfg.base)
            if held:
                step.skip(held[0])
                found["could_not_check"] += [number] * held[0].startswith(trial.BLOCKED)
                return held
            if facts["draft"]:  # one of ours that `pr --split` left a draft: GitHub merges no draft
                try:
                    gh.run(["pr", "ready", gh._pr(number), "--repo", gh._repo(slug)])
                except gh.GhError as refused:
                    step.skip(_said(refused))
                    return [f"GitHub refused to mark it ready for review: {_said(refused)}"]
                found["readied"].append(number)
            try:
                landing.merge(slug, facts, cfg.merge.method, cfg.merge.subject)
            except gh.GhError as refused:
                said = _said(refused)
                # It may have merged all the same, with only the answer lost. A read-back that fails too is
                # held like any other landing that could not be read back, so the next run looks again.
                commit, lost, checked = self._read_back(facts)
                if not commit and not lost:
                    step.skip(said)
                    return [landing.refused(said)]
            else:
                commit, lost, checked = self._read_back(facts)
            if not commit and not lost:
                step.skip("not merged yet")
                return ["GitHub took the merge but has not done it yet (a merge queue or auto-merge)"]
            if lost:  # it is on the base and cannot be taken back: write it down and stop the run
                records.add_pr_action(slug, number, facts["sha"], "incident",
                                      note=incidents.note(cfg.base, commit, lost))
                found["incident"] = {"number": number, "commit": commit, "reason": lost}
                if not checked:  # nothing the author has to know: the next run looks again
                    found["could_not_check"].append(number)
                    step.block(lost)
                    return []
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


def survey(args, landing_now: bool, trust) -> dict:
    """Every open PR read once, then sorted into ready, landed and skipped. Without landing_now (a dry
    run, or a run held by an open incident) nothing is changed."""
    cfg = args.config
    with steps.step(args, "read"):
        prs = sorted(gh.pr_list(args.slug, fields=staging.PR_FIELDS), key=lambda pr: pr.get("number", 0))
        looked = [staging.look(args.slug, pr, trust) for pr in prs]
    found = {"repo": args.slug, "base": cfg.base, "production": cfg.production, "dry_run": bool(args.dry_run),
             "open": len(looked), "ready": [], "landed": [], "skipped": [], "needs_review": [],
             "waiting_approval": [], "warnings": [], "incident": None, "retargeted": [], "readied": [],
             "restacked": [], "could_not_check": [], "staging": None, "ci": None}
    for decided in walk(looked, args, _Run(args, found, trust) if landing_now else None):
        facts, reasons = decided["facts"], decided["reasons"]
        entry = {key: facts[key] for key in ("number", "title", "author", "sha", "base", "head", "url")}
        if reasons:
            found["skipped"].append({**entry, "reasons": reasons})
        elif not decided["landed"]:
            found["ready"].append({**entry, "after": decided["parent"], "retarget": decided["retarget"],
                                   "draft": facts["draft"]})
        labels = {label.lower() for label in facts["labels"]}
        if (not facts["draft"] or facts["ours"]) and staging.PARKED not in labels and facts["review"]["state"] is None:
            found["needs_review"].append(facts["number"])  # stage asks no model: it says who is waiting for one
        if facts["checks"] and facts["checks"]["waiting"]:
            found["waiting_approval"].append({"number": facts["number"], "checks": facts["checks"]["waiting"]})
    found["needs_review"].sort()
    return found


def render(found: dict) -> str:
    lines = [f"{found['repo']}: {found['open']} open pull request(s), base {found['base']}"]
    lines += [f"would land  {_name(pr)} ({pr['author']}, {pr['sha'][:8]})" + (f" after #{pr['after']}" if pr["after"] else "")
              + (f", once it is retargeted to {found['base']}" if pr["retarget"] else "")
              + (", once it is marked ready for review" if pr["draft"] else "") for pr in found["ready"]]
    lines += [f"landed      {_name(pr)} ({pr['author']}, {pr['sha'][:8]}) as {pr['commit'][:8]}" for pr in found["landed"]]
    if found["readied"]:
        lines.append("marked ready for review: " + ", ".join(f"#{number}" for number in found["readied"]))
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
    if found["could_not_check"]:
        lines.append("could not be checked, which is never a pass: "
                     + ", ".join(f"#{number}" for number in found["could_not_check"]))
    if found["staging"]:
        lines.append(f"{staging.STAGING} is {found['staging']['state']} on {found['staging']['sha'][:8]}: "
                     f"{found['staging']['description']}")
    if found["ci"]:
        ci, at = found["ci"], found["ci"]["sha"][:8]
        lines.append({"started": f"started {ci['workflow']} on {at}, which had no run of it",
                      "moved": f"no run of {ci['workflow']} is seen on {at}: {ci['why']}. The next run looks at the new tip.",
                      "not seen": f"asked GitHub to start {ci['workflow']} on {found['base']}, but no run is seen on {at} "
                                  f"yet{': ' * bool(ci['why'])}{ci['why']}. The next run looks again.",
                      "has a run": f"{ci['workflow']} has a run on {at}",
                      "failed": f"CI was not started on {at}: {ci['why']}",
                      "not checked": f"{ci['why']}, so stage did not look whether CI runs on {at}. promote refuses a "
                                     "commit that has no checks."}[ci["state"]])
    if found["red"]:
        red = found["red"]
        lines.append(f"{found['base']} is red: {', '.join(red['checks'])} failing on {red['tip'][:8]}. It turned red with "
                     + (f"#{red['pr']} " if red["pr"] else "") + f"({red['commit'][:8]} {red['subject']}). "
                     "Nothing lands until it is green.")
    if found["dry_run"] and found["would_run"]:
        lines.append("then would run: " + ", ".join(found["would_run"]))
    if found["incident"]:
        lines.append(f"INCIDENT    #{found['incident']['number']}: {found['incident']['reason']}. The run stopped here.")
    return "\n".join(lines + [f"warning: {warning}" for warning in found["warnings"]])


def _close(args) -> int:
    """The way out for an incident whose cause will not go away: an admin closes it and says why."""
    number, why, actor = args.close_incident, " ".join(args.why.split()), config.actor()
    if not why:
        raise CmemError("--close-incident needs --why: say why the incident is closed", exit_code=2)
    rows = {row["pr"]: row for row in records.open_incidents(args.slug)}
    if number not in rows:
        raise CmemError(f"no open incident on #{number}. open: " + (", ".join(f"#{pr}" for pr in rows) or "none"),
                        exit_code=2)
    level = modes.permission(args.slug, actor)
    if level != "admin":
        raise CmemError(f"only an admin of {args.slug} may close an incident: {actor} has {level}. Nothing was changed.")
    records.add_pr_action(args.slug, number, rows[number]["sha"], "landed", note=f"incident closed by {actor}: {why}")
    cli.emit(args, {"closed_incident": {"number": number, "by": actor, "why": why}},
             f"closed the incident on #{number}: {why}")
    return 0


def _see_ci(args, found: dict) -> int:
    """GitHub starts CI on a branch, which may have moved since stage read its tip. So CI is reported as
    started on a commit only when a run is seen there. Returns the exit code this adds to the run."""
    ci, base = found["ci"], found["base"]
    if not ci or ci["state"] != "started":
        return 0
    try:
        commit = workflows.ran_on(args.slug, ci["workflow"], ci["sha"], lambda: staged.tip(args.repo, base))
    except CmemError as failed:
        ci.update(state="not seen", why=str(failed))
        return 3
    if not commit:
        ci.update(state="not seen")
    elif commit != ci["sha"]:
        ci.update(state="moved", why=f"{base} moved to {commit}, which has a run of it")
    return 0


def run(args) -> int:
    if not args.slug:
        raise CmemError("stage needs a repo whose origin is on GitHub (owner/name)", exit_code=2)
    if args.close_incident is not None:
        return _close(args)
    cfg, dry = args.config, args.dry_run
    args.detail.update(dry_run=bool(dry))  # bench reads this, nothing_to_do, and scheduled (set by cli)
    if not dry:  # stage exists to change the base branch: without the right to, nothing is read either
        modes.require_full(args.slug, config.actor(), "stage")
    trust = staging.Trust(args.slug, cfg.review.trusted_reviewers, cfg.stage.ci_account)
    tip = staged.tip(args.repo, cfg.base)
    if dry:
        still, closed = incidents.listed(args.slug), []
    else:
        with steps.step(args, "incidents"):
            incidents.adopt(args.slug, staging.status_on(args.slug, tip, staging.STAGING, trust), tip)
            still, closed = incidents.recheck(args.repo, args.slug, cfg)
    red = staged.red(args.repo, args.slug, tip)
    go = not dry and not still and not red
    found = survey(args, go, trust)
    found.update(incidents=still, closed_incidents=closed, red=red, would_run=[name for name, _ in staged.commands(cfg)])
    after = staged.finish(args, found, trust) if go else 0
    ci = (staged.start_ci(args, found) or _see_ci(args, found)) if go else 0
    args.detail.update({key: [pr["number"] for pr in found[key]] for key in ("ready", "landed", "skipped")})
    args.detail["incidents"] = [entry["number"] for entry in still] + ([found["incident"]["number"]] if found["incident"] else [])
    args.detail.update(staging=found["staging"], red=red, nothing_to_do=not (still or red or any(found[key] for key in (
        "ready", "landed", "retargeted", "readied", "restacked", "closed_incidents", "could_not_check", "staging", "ci"))))
    cli.emit(args, found, render(found))
    if found["incident"] and found["incident"]["number"] in found["could_not_check"]:
        return 3
    if found["incident"] or after == 1 or ((still or red) and not dry):
        return 1
    return 3 if found["could_not_check"] or 3 in (after, ci) else 0
