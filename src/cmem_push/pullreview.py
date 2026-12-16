"""Review one pull request from start to finish: read it, brief the reviewer, judge it, record it, publish it.

    result = review_pull(args, cfg, run, "7", Options(publish=True))

The diff is made here from the PR's merge base to its head. A head that already has a cmem-push/review
status is left alone unless forced, and a head that changes the same lines as one that already passed
takes that pass without a new review. Whatever cannot be read, fetched or asked raises
a CmemError that says so: a review that did not run is exit 3 and never sets a status.
"""
import re
from dataclasses import dataclass

from . import (CmemError, briefing, carrying, changes, context, gh, gitio, handoff, history, judging, ledger, lessons,
               parking, paths, pieces, proving, records, routing, steps, verdicts)
from .secrets import SECRET, has_secret

FIELDS = "number,title,body,url,state,isDraft,author,baseRefName,headRefName,headRefOid,labels,isCrossRepository"
VERDICTS = ("success", "failure", "error")  # a pending status is no verdict
RUNS = 200  # review runs looked through for pieces that passed before
_SHA = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")


@dataclass
class Options:
    publish: bool = False   # set the status and post the comment
    force: bool = False     # review a head that already has a status
    comment: bool = False   # advisory mode: post the report as one comment
    mode: str = "full"
    why_quiet: str = ""     # why nothing is posted, for the report
    label: str = ""         # put before each step's name: "#7 " when several pull requests are reviewed


def review_pull(args, cfg, run, ref, opts: Options) -> verdicts.Result:
    slug, repo = args.slug, args.repo
    with steps.step(args, opts.label + "pull request"):
        pr = gh.pr_view(slug, ref, FIELDS)
        try:
            number, sha, base, title = int(pr["number"]), pr["headRefOid"], pr["baseRefName"], str(pr["title"])
            result = verdicts.Result(number, str(pr.get("url") or ""), sha, title, threshold=cfg.review.threshold,
                                     base=base, mode=opts.mode)
            state = pr["state"]
        except (KeyError, TypeError, ValueError) as exc:
            raise gh.GhError(f"gh gave an unexpected answer for the pull request: {type(exc).__name__} {exc}") from None
        if not isinstance(sha, str) or not _SHA.fullmatch(sha):
            raise gh.GhError(f"gh gave an unexpected head for PR #{number}: {sha!r}")
        if state != "OPEN":
            raise CmemError(f"PR #{number} is {str(state).lower()}, so there is nothing to review", exit_code=2)
        labelled = parking.labelled(pr)
        if not opts.force:
            had = next((s for s in gh.statuses(slug, sha) if s["context"] == verdicts.CONTEXT and s["state"] in VERDICTS),
                       None)
            parked = bool(had) and had["state"] != "success" and parking.was(had["description"])
            if parked and not labelled:
                result.notes.append(f"The label `{parking.LABEL}` was removed, so this head is reviewed again.")
            elif had:
                result.outcome, result.already = ("pass" if had["state"] == "success" else "fail"), True
                result.reason = (f"this head already has a {verdicts.CONTEXT} status ({had['state']}: "
                                 f"{had['description']}); --force reviews it again")
                if parked:
                    result.reason = (f"this pull request is parked ({had['description']}); remove the label "
                                     f"`{parking.LABEL}` or push a new commit to put it back in the queue")
                return result
            elif labelled:
                result.notes.append("A new commit arrived on a parked pull request, so it is back in the queue.")
    with steps.step(args, opts.label + "diff"):
        start = _fetch(repo, pr)
        diff = paths.diff(repo, start, sha)
        names = list(dict.fromkeys(item.path for item in paths.split_diff(diff)))
        result.diff_hash = changes.digest(diff)
        if not names:
            raise CmemError(f"PR #{number} changes nothing against {base}, so there is nothing to review", exit_code=2)
        if has_secret(diff):  # jury.ask and jev would refuse it too; said here so the PR gets an answer
            hits = paths.pattern_hits(diff, [{"name": "secret", "pattern": SECRET.pattern}])
            where = ", ".join(dict.fromkeys(f"{hit['path']}:{hit['line']}" for hit in hits)) or "in a removed line"
            result.outcome = "fail"
            result.reason = (f"the diff matches a secret pattern ({where}), so it was sent to no reviewer and "
                             "no scorer")
            _publish(args, cfg, run, result, opts, hosted=False, labelled=labelled)  # nobody else reads it either
            return result
    if not opts.force:
        with steps.step(args, opts.label + "carry") as step:
            old = carrying.find(slug, cfg, run, number, sha, result.diff_hash)
            if old is None:
                step.skip("no earlier head passed with this diff")
        if old:
            result.outcome, result.carried_from = "pass", old
            result.reason = (f"it adds and removes the same lines as {old[:12]}, which passed, so that pass was "
                             "carried to this head")
            _publish(args, cfg, run, result, opts, hosted=False, labelled=labelled)
            return result
    if handoff.wanted(pr, opts) and handoff.over(cfg, repo, start, sha):
        with steps.step(args, opts.label + "split") as step:
            made = handoff.split(args, pr)
            if not made.parts:
                step.skip(made.why)
        if made.parts:  # the parts are reviewed instead; this head must not be merged beside them
            result.outcome, result.split = "fail", made.parts
            result.reason = (f"it is over the size limit, so `pr --split` made it a stack of {len(made.parts)} pull "
                             f"requests ({', '.join(f'#{n}' for n in made.parts)}): review and merge those instead")
            with steps.step(args, opts.label + "publish"):  # pr --split has told the pull request where it went
                gh.set_status(slug, sha, verdicts.CONTEXT, result.state, verdicts.describe(result))
                result.published = True
            return result
        result.notes.append(f"This pull request is over the size limit and was not split ({made.why}), so it was "
                            "reviewed here.")
    with steps.step(args, opts.label + "brief"):
        rules = context.load(repo, f"origin/{base}", list(cfg.review.context_files), cfg.review.context_chars)
        threads, cut = briefing.threads(slug, number)
        learned = lessons.find(title, names)
        result.rules, result.lessons, result.threads = rules.to_dict(), learned.to_dict(), len(threads)
        subject = judging.Subject(
            pr_text=briefing.pr_text(title, pr.get("body")), diff=_sent(repo, cfg, start, sha, diff, result),
            stat=gitio.diff_stat(repo, start, sha), names=names, pairs=list(cfg.split.pairs),
            file_map=lambda: pieces.file_map(names, lambda name: _start(repo, sha, name)),
            checks=_checks(slug, sha), rules=rules.text(), lessons=learned.text(), threads=threads, threads_cut=cut,
            flagged=briefing.flagged_text(paths.groups(names, flagged=list(cfg.paths.flagged))["flagged"]),
            passed={} if opts.force else piece_passes(slug, number))
    with steps.step(args, opts.label + "earlier findings"):
        result.earlier = history.earlier(run, repo, slug, number, sha, diff)
    with steps.step(args, opts.label + "route"):
        summary = subject.pr_text + "\n\nChanged files:\n" + "\n".join(names[:200])
        route = routing.route(run, cfg, cfg.review.author, summary,
                              {"title": title, "paths": names, "bytes": len(diff.encode("utf-8", "surrogateescape"))})
        result.routed_by = route.routed_by
    with steps.step(args, opts.label + "review") as step:
        with proving.Prover(run, cfg, repo, slug, number, sha, fork=bool(pr.get("isCrossRepository"))) as proof:
            outcome = judging.judge(run, cfg, route.order, subject, result.earlier, _recorder(slug, result, run),
                                    proof.prove)
        result.outcome, result.reason, result.rounds = outcome.decision, outcome.reason, outcome.rounds
        result.pieces, result.reused, result.piece_passes = outcome.pieces, outcome.reused, outcome.passes
        result.heads = parking.heads(slug, number, sha)
        result.parked = parking.due(cfg, result, result.heads)
        if result.exit_code:
            step.fail(result.parked and f"parked: {result.parked}" or result.reason)
    _publish(args, cfg, run, result, opts, hosted=not result.parked, labelled=labelled)
    return result


def _publish(args, cfg, run, result, opts, hosted=True, labelled=False) -> None:
    """Post the verdict. A parked pull request gets its label and record first, so a status that says
    parked is never on a pull request without the label; one that is back in the queue loses the label."""
    if opts.why_quiet:
        result.notes.append(f"No status was set ({opts.why_quiet}).")
    body = verdicts.markdown(result, run)
    if opts.publish:
        with steps.step(args, opts.label + "publish"):
            if result.parked:
                parking.park(args.slug, result)
            elif labelled:
                parking.release(args.slug, result.number)
            verdicts.publish(args.slug, result, body, hosted and cfg.review.hosted)
    elif opts.comment:
        with steps.step(args, opts.label + "comment"):
            gh.pr_comment(args.slug, result.number, body)


def piece_passes(slug, number) -> dict:
    """Piece digest -> score for the pieces of this pull request that passed in an earlier run here. It
    is read from this machine's own run rows, which only this tool writes; a machine without them
    (a fresh CI runner) keeps nothing and reviews every piece."""
    found = {}
    for row in ledger.recent_runs(RUNS, command="review"):  # newest first, so the newest score for a piece wins
        for pull in (row.get("detail") or {}).get("pulls") or []:
            if pull.get("repo") == slug and pull.get("pr") == number:
                for digest, score in (pull.get("pieces") or {}).items():
                    found.setdefault(digest, score)
    return found


def _recorder(slug, result, run):
    """Write each round to the ledger as it ends: one reviews row per review, one findings row per finding."""
    spent = [run.jev_cost]

    def on_round(current) -> None:
        cost, spent[0] = (run.jev_cost - spent[0]) / max(len(current.parts), 1), run.jev_cost
        for part in current.parts:
            review = part.review
            row = records.add_review(slug, result.number, result.sha, review.reviewer, current.number, review.model or "",
                                     result.routed_by, review.seconds, review.verdict, score=part.score, cost=cost,
                                     findings=[])
            ids = records.add_findings(row, [(item.severity, item.text) for item in part.items])
            for item, ident in zip(part.items, ids):
                item.id = ident
                if item.state == judging.DISPUTED:
                    records.set_finding_outcome(ident, "dismissed", f"disputed: {item.why}")
                elif item.state:  # confirmed: open, with where its failing test is kept. unproven: open, with why
                    records.set_finding_outcome(ident, "open", item.test or f"{item.state}: {item.why}")
            result.records.setdefault("reviews", []).append(row)
    return on_round


def _sent(repo, cfg, start, sha, diff, result) -> str:
    """The diff a reviewer is sent: without the files the size count leaves out (lockfiles, limits.exclude,
    generated files), which are named in the report. Whatever is left out, the hash is of the whole diff."""
    size = paths.measure(repo, start, sha, handoff.excluded(cfg))
    out = {path: why for path, why in size.left_out.items() if why != "binary"}
    kept = "".join(item.text for item in paths.split_diff(diff) if item.path not in out)
    if not out or not kept:
        return diff
    result.notes.append("Left out of what the reviewer was sent: "
                        + "; ".join(f"{path} ({why})" for path, why in out.items()) + ".")
    return kept


def _start(repo, sha, name):
    """The first lines of a changed file at the head, for the list of files that goes with every piece."""
    shown = gitio.run(repo, "show", f"{sha}:{name}")
    return "\n".join(shown.out.splitlines()[:20]) if shown.ok else None


def _has(repo, sha) -> bool:
    return gitio.run(repo, "cat-file", "-e", f"{sha}^{{commit}}").ok


def _fetch(repo, pr) -> str:
    """Make sure the base branch and the PR's head commit are here, and return their merge base."""
    number, sha, base, branch = pr["number"], pr["headRefOid"], pr["baseRefName"], pr.get("headRefName")
    gitio.fetch(repo, "origin", base)
    for ref in (branch, f"pull/{number}/head"):
        if _has(repo, sha):
            break
        try:
            gitio.fetch(repo, "origin", ref)
        except gitio.GitError:
            continue  # a contributor's branch is not on origin; the pull ref is tried next
    if not _has(repo, sha):
        raise CmemError(f"cannot get the head of PR #{number} ({sha[:12]}) from origin, so there is no diff to review")
    return gitio.merge_base(repo, f"origin/{base}", sha)


def _checks(slug, sha) -> str:
    runs = gh.check_runs(slug, sha)
    return "\n".join(f"{run['name']}: {run['conclusion'] or run['status']}" for run in runs) or "no check has run on this head"
