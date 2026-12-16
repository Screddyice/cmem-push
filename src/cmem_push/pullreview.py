"""Review one pull request from start to finish: read it, brief the reviewer, judge it, record it, publish it.

    result = review_pull(args, cfg, run, "7", Options(publish=True))

The diff is made here from the PR's merge base to its head, byte for byte. A head that already has a
cmem-push/review status is left alone unless forced, and a head whose diff already passed on an
earlier head takes that pass without a new review. Whatever cannot be read, fetched or asked raises
a CmemError that says so: a review that did not run is exit 3 and never sets a status.
"""
import re
from dataclasses import dataclass

from . import (CmemError, briefing, carrying, context, gh, gitio, history, judging, lessons, paths, pieces, proving,
               records, routing, steps, verdicts)
from .secrets import SECRET, has_secret

FIELDS = "number,title,body,url,state,isDraft,author,baseRefName,headRefName,headRefOid,labels,isCrossRepository"
VERDICTS = ("success", "failure", "error")  # a pending status is no verdict
_SHA = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")


@dataclass
class Options:
    publish: bool = False   # set the status and post the comment
    force: bool = False     # review a head that already has a status
    comment: bool = False   # advisory mode: post the report as one comment
    mode: str = "full"
    why_quiet: str = ""     # why nothing is posted, for the report


def review_pull(args, cfg, run, ref, opts: Options) -> verdicts.Result:
    slug, repo = args.slug, args.repo
    with steps.step(args, "pull request"):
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
        if not opts.force:
            had = next((s for s in gh.statuses(slug, sha) if s["context"] == verdicts.CONTEXT and s["state"] in VERDICTS),
                       None)
            if had:
                result.outcome, result.already = ("pass" if had["state"] == "success" else "fail"), True
                result.reason = (f"this head already has a {verdicts.CONTEXT} status ({had['state']}: "
                                 f"{had['description']}); --force reviews it again")
                return result
    with steps.step(args, "diff"):
        start = _fetch(repo, pr)
        diff = paths.diff(repo, start, sha)
        names = list(dict.fromkeys(item.path for item in paths.split_diff(diff)))
        result.diff_hash = verdicts.diff_hash(diff)
        if not names:
            raise CmemError(f"PR #{number} changes nothing against {base}, so there is nothing to review", exit_code=2)
        if has_secret(diff):  # jury.ask and jev would refuse it too; said here so the PR gets an answer
            hits = paths.pattern_hits(diff, [{"name": "secret", "pattern": SECRET.pattern}])
            where = ", ".join(dict.fromkeys(f"{hit['path']}:{hit['line']}" for hit in hits)) or "in a removed line"
            result.outcome = "fail"
            result.reason = (f"the diff matches a secret pattern ({where}), so it was sent to no reviewer and "
                             "no scorer")
            _publish(args, cfg, run, result, opts, hosted=False)  # nobody else is asked to read it either
            return result
    if not opts.force:
        with steps.step(args, "carry") as step:
            old = carrying.find(slug, cfg, run, number, sha, result.diff_hash)
            if old is None:
                step.skip("no earlier head passed with this diff")
        if old:
            result.outcome, result.carried_from = "pass", old
            result.reason = (f"the diff is the one that passed on {old[:12]}, byte for byte, so that pass was "
                             "carried to this head")
            _publish(args, cfg, run, result, opts, hosted=False)
            return result
    with steps.step(args, "brief"):
        rules = context.load(repo, f"origin/{base}", list(cfg.review.context_files), cfg.review.context_chars)
        threads, cut = briefing.threads(slug, number)
        learned = lessons.find(title, names)
        result.rules, result.lessons, result.threads = rules.to_dict(), learned.to_dict(), len(threads)
        subject = judging.Subject(
            pr_text=briefing.pr_text(title, pr.get("body")), diff=_sent(repo, cfg, start, sha, diff, result),
            stat=gitio.diff_stat(repo, start, sha), names=names, pairs=list(cfg.split.pairs),
            file_map=lambda: pieces.file_map(names, lambda name: _start(repo, sha, name)),
            checks=_checks(slug, sha), rules=rules.text(), lessons=learned.text(), threads=threads, threads_cut=cut,
            flagged=briefing.flagged_text(paths.groups(names, flagged=list(cfg.paths.flagged))["flagged"]))
    with steps.step(args, "earlier findings"):
        result.earlier = history.earlier(run, repo, slug, number, sha, diff)
    with steps.step(args, "route"):
        summary = subject.pr_text + "\n\nChanged files:\n" + "\n".join(names[:200])
        route = routing.route(run, cfg, cfg.review.author, summary,
                              {"title": title, "paths": names, "bytes": len(diff.encode("utf-8", "surrogateescape"))})
        result.routed_by = route.routed_by
    with steps.step(args, "review") as step:
        with proving.Prover(run, cfg, repo, slug, number, sha) as proof:
            outcome = judging.judge(run, cfg, route.order, subject, result.earlier, _recorder(slug, result, run),
                                    proof.prove)
        result.outcome, result.reason, result.rounds = outcome.decision, outcome.reason, outcome.rounds
        result.pieces = outcome.pieces
        if result.exit_code:
            step.fail(result.reason)
    _publish(args, cfg, run, result, opts)
    return result


def _publish(args, cfg, run, result, opts, hosted=True) -> None:
    if opts.why_quiet:
        result.notes.append(f"No status was set ({opts.why_quiet}).")
    body = verdicts.markdown(result, run)
    if opts.publish:
        with steps.step(args, "publish"):
            verdicts.publish(args.slug, result, body, hosted and cfg.review.hosted)
    elif opts.comment:
        with steps.step(args, "comment"):
            gh.pr_comment(args.slug, result.number, body)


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
    made = [entry if isinstance(entry, str) else entry["glob"] for entry in cfg.paths.generated]
    size = paths.measure(repo, start, sha, [*cfg.limits.exclude, *made])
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
