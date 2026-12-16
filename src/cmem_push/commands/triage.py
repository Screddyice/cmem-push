"""triage: take stock of the open PRs and say what should happen to each. It changes nothing on GitHub
unless asked to: --comment posts each new verdict as one comment on its PR, and --apply carries out
settled close and hold verdicts (full mode only)."""
from .. import CmemError, cli, config, decision, gh, gitio, jev, jury, modes, paths, records, reviewing, steps
from .. import triage_apply, triage_facts, triage_landed, triage_stock, triage_verdict

HEADER = ("PR", "author", "verdict", "conf", "edit", "mergeable", "CI", "reason")


class _OverLimit(Exception):
    """This run has asked models about as many PRs as --limit allows."""


def register(subparsers):
    parser = subparsers.add_parser("triage", help="take stock of the open PRs and give each a verdict")
    parser.add_argument("--pr", type=int, nargs="+", action="extend", metavar="N", help="only these PRs")
    parser.add_argument("--author", metavar="LOGIN", help="only PRs opened by this account")
    parser.add_argument("--limit", type=int, metavar="N", help="ask models about at most N PRs in this run")
    parser.add_argument("--comment", action="store_true", help="post each new verdict as one comment on its PR")
    parser.add_argument("--apply", action="store_true", help="carry out close and hold verdicts (needs write access)")
    parser.set_defaults(func=run)


def _row(pr) -> dict:
    return {"pr": int(pr["number"]), "author": (pr.get("author") or {}).get("login", ""),
            "title": str(pr.get("title") or ""), "head": pr.get("headRefOid") or "", "state": "unread",
            "verdict": None, "next": None, "confidence": None, "reason": "", "judged": False, "gaps": [],
            "overlaps": None, "may_edit": None, "mergeable": None, "ci": None, "landed": None, "recorded": None}


def _table(rows) -> str:
    def cells(row):
        shown = row["verdict"] or ("-" if row["state"] in ("new", "approved", "unread") else f"({row['state']})")
        conf = "" if row["confidence"] is None else f"{row['confidence']:.2f}"
        edit = {True: "yes", False: "no", None: "?"}[row["may_edit"]]
        return (f"#{row['pr']}", row["author"], shown, conf, edit, row["mergeable"] or "?", row["ci"] or "?",
                " ".join(row["reason"].split())[:160])
    lines = [HEADER, *map(cells, rows)]
    widths = [max(len(line[at]) for line in lines) for at in range(len(HEADER) - 1)]
    return "\n".join("  ".join([cell.ljust(width) for cell, width in zip(line, widths)] + [line[-1]]).rstrip()
                     for line in lines)


def comment_body(row, mode) -> str:
    """The report for one PR, as the comment --comment posts."""
    verdict = row["verdict"] or "no verdict yet"
    conf = "" if row["confidence"] is None else f" (confidence {row['confidence']:.2f})"
    lines = [f"**cmem-push triage: {verdict}**{conf}", "", row["reason"]]
    lines += ["", "What is left to do:"] + [f"{at}. {gap}" for at, gap in enumerate(row["gaps"], 1)] if row["gaps"] else []
    lines += ["", f"Checks: {row['ci']}. Mergeable: {row['mergeable']}. Already on the base: {row['landed']['detail']}."]
    lines += ["", "This is a report from a triage run" + (" in advisory mode" if mode != modes.FULL else "")
              + ". Nothing on this pull request was changed."]
    return "\n".join(lines)


def run(args) -> int:
    cfg, slug, repo = args.config, args.slug, args.repo
    if args.limit is not None and args.limit < 0:
        raise CmemError("--limit takes a number of PRs, 0 or more", exit_code=2)
    actor = config.actor()
    if args.apply:  # the work --apply exists for cannot happen without write access: stop before any model is asked
        modes.require_full(slug, actor, "triage --apply")
    mode = modes.mode(slug, actor)
    with steps.step(args, "take stock"):
        gitio.fetch(repo)
        imported, notes = triage_stock.imported(repo, cfg["triage"]["import"])
        last = triage_stock.last_rows(slug, imported)
        prs = triage_facts.open_prs(slug, [cfg["base"], cfg["production"]])
        absent = sorted(set(args.pr or []) - {pr["number"] for pr in prs})
        if absent:
            raise CmemError("not an open PR into " + " or ".join(dict.fromkeys([cfg["base"], cfg["production"]]))
                            + ": " + ", ".join(f"#{number}" for number in absent), exit_code=2)
        shapes, unread = {}, {}
        for pr in prs:
            try:
                ref = triage_landed.fetch_head(repo, pr["number"], pr["headRefOid"])
                shapes[pr["number"]] = triage_facts.shape(repo, pr, ref, f"origin/{pr['baseRefName']}")
            except CmemError as exc:
                unread[pr["number"]] = str(exc)
    wanted = [pr for pr in prs if (not args.pr or pr["number"] in args.pr)
              and (not args.author or (pr.get("author") or {}).get("login") == args.author)]
    models, author = jury.Run(), cfg["review"]["author"]
    state = {"reviewers": None, "down": "", "asked": 0, "rules": {}}
    checks, patch_ids = triage_facts.Checks(slug), triage_landed.PatchIds(repo)

    def reviewers():
        if state["down"]:
            raise reviewing.ReviewBlocked(state["down"])
        if args.limit is not None and state["asked"] >= args.limit:
            raise _OverLimit()
        if state["reviewers"] is None:
            state["reviewers"] = jury.reviewers(author, models)
        state["asked"] += 1
        return state["reviewers"]

    rows, changed, known, failed = [], [], {}, []
    with steps.step(args, "verdicts"):
        for pr in wanted:
            row = _row(pr)
            rows.append(row)
            number, base_ref = row["pr"], f"origin/{pr['baseRefName']}"
            try:
                if number in unread:
                    raise CmemError(unread[number])
                approved = (last.get(number) or {}).get("action") == "approved"
                facts = triage_facts.gather(repo, slug, cfg, pr, shapes, base_ref, checks, approved, patch_ids)
            except CmemError as exc:
                row["reason"] = f"could not be read: {exc}"
                continue
            known[number] = facts
            stock = triage_stock.take(last.get(number), row["head"], facts["pushed_at"], facts["comments"], row["author"])
            row.update(state=stock.state, may_edit=facts["may_edit"], mergeable=facts["mergeable"],
                       ci=facts["ci"]["summary"], landed=facts["landed"], reason=stock.why)
            if not stock.judge:
                if stock.state == "triaged":
                    name, (reason, overlaps) = stock.last["verdict"], triage_verdict.reason_from(stock.last["note"])
                    row.update(verdict=name, confidence=stock.last.get("confidence"), reason=reason, overlaps=overlaps,
                               gaps=triage_verdict.gaps_from(stock.last["note"]), stands=stock.why,
                               next=(cfg["triage"]["verdicts"].get(name) or {}).get("next"))
                continue
            if base_ref not in state["rules"]:
                state["rules"][base_ref] = triage_verdict.repo_rules(repo, base_ref, cfg, models)
            mine = shapes[number]
            try:
                found = triage_verdict.judge(models, cfg, facts, pr.get("body"), paths.diff(repo, mine["fork"], mine["head"]),
                                             state["rules"][base_ref], reviewers, author)
            except _OverLimit:
                row["reason"] = f"not judged in this run: --limit {args.limit} was reached"
                continue
            except (reviewing.ReviewBlocked, jev.JevError, jury.JuryError, decision.DecisionError) as exc:
                state["down"] = state["down"] or str(exc)
                row["reason"] = f"not judged: {state['down']}"
                continue
            row.update(verdict=found.name, next=found.next, confidence=found.confidence, reason=found.reason,
                       judged=True, gaps=found.gaps, overlaps=found.overlaps, opinions=found.opinions)
            if found.settled:
                row["recorded"] = records.add_pr_action(slug, number, row["head"], "triaged", verdict=found.name,
                                                        confidence=found.confidence, note=triage_verdict.note(found))
            else:
                row["recorded"] = records.add_pr_action(slug, number, row["head"], "blocked",
                                                        note=f"triage did not settle: {found.reason}")
    if args.apply:
        with steps.step(args, "apply") as applying:
            for row in (row for row in rows if row["verdict"] and row["state"] != "unread"):
                number, facts = row["pr"], known[row["pr"]]
                try:
                    if row["next"] == "close":
                        changed.append(triage_apply.close(repo, slug, row, facts, shapes))
                    elif row["next"] == "hold":
                        changed.append(triage_apply.hold(slug, row, facts))
                    else:
                        notes.append(f"#{number}: {row['verdict']} is left for "
                                     + {"land": "stage", "finish": "resolve"}.get(row["next"], "a person"))
                except CmemError as exc:
                    failed.append(number)
                    notes.append(f"#{number} was not {'closed' if row['next'] == 'close' else 'held'}: {exc}")
                    applying.block(f"#{number}")
    if args.comment:
        with steps.step(args, "comment"):
            for row in (row for row in rows if row["judged"] and f"closed #{row['pr']}" not in changed):
                gh.pr_comment(slug, row["pr"], comment_body(row, mode))
                changed.append(f"commented on #{row['pr']}")
    failed += [row["pr"] for row in rows if row["state"] == "unread"]
    notes += models.notes + [f"{peer} was skipped: {why}" for peer, why in models.skipped.items()]
    notes += [f"no model could be asked: {state['down']}"] if state["down"] else []
    args.detail.update(records=[row["recorded"] for row in rows if row["recorded"]], jev_calls=models.jev_calls,
                       jev_cost=models.jev_cost, mode=mode)
    said = ("Advisory mode: " if mode != modes.FULL else "") + (
        "; ".join(changed) + "." if changed else "Nothing was changed on GitHub.")
    cli.emit(args, {"repo": slug, "mode": mode, "prs": rows, "notes": notes, "changed": changed,
                    "jev": {"calls": models.jev_calls, "cost": models.jev_cost}},
             "\n".join([_table(rows) if rows else "No open PR to look at.", *notes, said]))
    return 3 if failed or state["down"] else 0
