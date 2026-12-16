"""resolve: finish a PR that cannot land as it is, in a worktree of its own head. Without --push the
result stays in that worktree and the report says what would be pushed. --push (full mode only) puts
new commits on top of the author's and tells the PR once."""
from .. import CmemError, cli, config, gh, gitio, jury, modes, paths, records, router, staging, steps
from .. import resolve_instructions, resolve_loop, resolve_push, resolve_tree, triage_facts, triage_landed, triage_verdict

FIELDS = triage_facts.FIELDS + ",headRepository"

LEFT_ALONE = ("blocked", "held", "incident")  # --all does not come back to these until the head moves


def register(subparsers):
    parser = subparsers.add_parser("resolve", help="finish a PR that cannot land as it is, on its own branch")
    parser.add_argument("--pr", type=int, metavar="N", help="work on this PR")
    parser.add_argument("--all", action="store_true", help="work on every open PR that cannot land as it is")
    parser.add_argument("--own", action="store_true",
                        help="with --all: only PRs from a branch of this repo that are not a person's draft")
    parser.add_argument("--push", action="store_true", help="push the result and comment once (needs write access)")
    parser.add_argument("--instructions", action="store_true",
                        help="check the agent instruction files against each other and the repo")
    parser.add_argument("--open-pr", action="store_true", help="with --instructions: open a PR with what the checks settled")
    parser.set_defaults(func=run)


def gap_list(slug, cfg, number, head) -> list[str]:
    """What is left to do on a PR: the gap list of a standing finish verdict, and open blocking findings."""
    gaps, last = [], records.last_pr_action(slug, number)
    if last and last["action"] == "triaged" and last["sha"] == head:
        if (cfg["triage"]["verdicts"].get(last["verdict"]) or {}).get("next") == "finish":
            gaps += triage_verdict.gaps_from(last["note"])
    gaps += [found["text"] + (f" (a test that fails because of it: {found['note']})" if found["note"] else "")
             for found in records.open_findings(slug, number) if found["severity"] == "blocking"]
    return gaps


def _one(repo, slug, cfg, pr, rules, always) -> tuple[dict, object]:
    """Work on one PR and say how it ended, with the job when there is a result to deliver. Raises CmemError
    when it could not be worked on at all."""
    number, head = int(pr["number"]), pr["headRefOid"]
    row = {"pr": number, "head": head, "branch": pr.get("headRefName") or "", "state": "nothing", "reason": "",
           "kinds": [], "attempts": 0, "diagnosis": "", "failures": [], "restored": [], "commits": [], "notes": [],
           "new_head": None, "worktree": None, "would_push": None, "pushed": None, "gaps": [], "work": [], "unchanged": False}
    last = records.last_pr_action(slug, number)
    if not always and last and last["action"] in LEFT_ALONE and last["sha"] == head:
        return {**row, "state": "skipped", "reason": f"recorded {last['action']} on this head: {last['note']}"}, None
    triage_landed.fetch_head(repo, number, head)
    base_ref = f"origin/{pr['baseRefName']}"
    names = gitio.diff_names(repo, gitio.merge_base(repo, base_ref, head), head)
    approved = bool(last and last["action"] == "approved")
    held = paths.protected_gate(names, cfg["paths"]["protected"], (pr.get("author") or {}).get("login", ""), approved)
    if held:
        return {**row, "state": "skipped", "reason": held[0]}, None
    gaps = gap_list(slug, cfg, number, head)
    carries = any(paths.matches(name, cfg["paths"]["generated"], "paths.generated") for name in names)
    if not always and not (gaps or carries or triage_facts.mergeable(slug, pr) == "CONFLICTING"):
        return {**row, "reason": "nothing to finish: no conflict, no generated file, no open gap"}, None
    tree = resolve_tree.prepare(repo, number, head, base_ref, cfg["paths"]["generated"])
    job, conflicts = resolve_loop.Job(repo, slug, cfg, pr, tree, rules(base_ref), approved), list(tree.conflicts)
    done = [resolve_loop.work(job, "merge", [])] if tree.conflicts else []
    if (not done or done[-1].verified) and job.tree.gaps + gaps:
        done.append(resolve_loop.work(job, "gaps", job.tree.gaps + gaps))
    tree = job.tree
    row.update(restored=tree.restored, worktree=str(tree.path), kinds=[out.kind for out in done], gaps=gaps,
               work=[{"kind": out.kind, "diagnosis": out.diagnosis, "conflicts": conflicts} for out in done],
               attempts=sum(out.attempts for out in done), notes=[note for out in done for note in out.notes],
               commits=gitio.git(tree.path, "log", "--first-parent", "--reverse", "--format=%s", f"{head}..HEAD").splitlines()
               if tree.merge or tree.up_to_date else [])
    if not done:
        return {**row, "reason": "nothing to finish: the base merges in cleanly and no gap is open"}, None
    row.update(diagnosis=done[-1].diagnosis, failures=done[-1].failures)
    if not done[-1].verified:
        return {**row, "state": "blocked", "reason": "; ".join(done[-1].failures)}, job
    if done[-1].kind == "gaps" and not done[-1].files and gaps:  # "FILES: none" closes no gap it was given
        said = f"the model found nothing to change for {len(gaps)} open gap{'s' * (len(gaps) > 1)}"
        return {**row, "state": "blocked", "reason": said, "failures": [said], "unchanged": True}, job
    new_head = gitio.head_sha(tree.path)
    return {**row, "state": "finished", "new_head": new_head, "would_push": f"{new_head[:7]} to {row['branch']}"}, job


def _line(row) -> str:
    if row["state"] in ("finished", "handed"):
        where = f"pushed to {row['pushed']}" if row["pushed"] else f"would push {row['would_push']}"
        return (f"#{row['pr']} finished in {row['attempts']} attempt(s); {where} "
                f"({len(row['commits'])} new commit(s), kept in {row['worktree']})")
    if row["state"] == "blocked":
        return (f"#{row['pr']} blocked after {row['attempts']} attempt(s): {row['reason']}"
                + (f" | diagnosis: {' '.join(row['diagnosis'].split())}" if row["diagnosis"] else ""))
    return f"#{row['pr']} {row['state']}: {row['reason']}"


def run(args) -> int:
    cfg, slug, repo = args.config, args.slug, args.repo
    if sum(map(bool, (args.pr, args.all, args.instructions))) != 1:
        raise CmemError("resolve takes --pr N, --all or --instructions, one of them", exit_code=2)
    if args.open_pr and not args.instructions or args.push and args.instructions or args.own and not args.all:
        raise CmemError("--open-pr goes with --instructions, --push with --pr or --all, and --own with --all",
                        exit_code=2)
    if args.instructions:
        with steps.step(args, "instructions"):
            data, text = resolve_instructions.run(repo, slug, cfg, args.open_pr)
        cli.emit(args, data, text)
        return 0
    if args.push:  # the work --push exists for cannot happen without write access: stop before any model is asked
        modes.require_full(slug, config.actor(), "resolve --push")
    with steps.step(args, "read"):
        gitio.fetch(repo)
        if args.pr:
            prs = [gh.pr_view(slug, args.pr, FIELDS)]
            if prs[0].get("state") != "OPEN":
                raise CmemError(f"PR #{args.pr} is not open", exit_code=2)
        else:
            prs = triage_facts.open_prs(slug, [cfg["base"], cfg["production"]], FIELDS)  # a fork's name: where to push
    models, kept, rows, down, changed = jury.Run(), {}, [], "", []

    def rules(base_ref):
        if base_ref not in kept:
            kept[base_ref] = triage_verdict.repo_rules(repo, base_ref, cfg, models)
        return kept[base_ref]

    with steps.step(args, "finish"):
        for pr in prs:
            failed = {"pr": int(pr["number"]), "head": pr.get("headRefOid"), "state": "error"}
            if down:
                rows.append({**failed, "reason": f"not tried: {down}"})
                continue
            if args.own and not staging.owned(pr):
                rows.append({**failed, "state": "skipped", "reason": "not one of ours (a fork's branch or a "
                             "person's draft): --own leaves it alone"})
                continue
            try:
                row, job = _one(repo, slug, cfg, pr, rules, always=bool(args.pr))
                rows.append(row)
                if args.push and row["state"] == "finished":
                    changed.append(resolve_push.deliver(repo, slug, cfg, pr, row, job))
                if args.push and row["state"] == "blocked":  # also when the author's new commits broke the result
                    changed.append(resolve_push.give_up(slug, row))
            except (router.RouterError, resolve_loop.NoModel) as exc:
                down = str(exc)
                rows.append({**failed, "reason": down})
            except CmemError as exc:
                rows[:] = [row for row in rows if row["pr"] != failed["pr"]] + [{**failed, "reason": str(exc)}]
    states = [row["state"] for row in rows]
    changed = [what for what in changed if what]
    cli.emit(args, {"repo": slug, "prs": rows, "notes": models.notes, "changed": changed},
             "\n".join([*map(_line, rows), *models.notes, "; ".join(changed) or "Nothing was pushed or posted."] if rows
                       else ["No open PR to work on."]))
    return 3 if "error" in states or any(row.get("unchanged") for row in rows) else 1 if "blocked" in states else 0
