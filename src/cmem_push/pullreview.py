"""Review one pull request from start to finish: read it, brief the reviewer, judge it, record it, publish it.

    result = review_pull(args, cfg, run, "7", Options(publish=True))

The diff is made here from the PR's merge base to its head. A head that already has a cmem-push/review
status from an account `stage` would trust (an admin, or a login in review.trusted_reviewers) is left
alone unless forced; one set by anyone else is not counted, and the head is reviewed, and a head that changes the same lines as one that already passed
takes that pass without a new review; one that repeats a change with an open blocking finding fails the
same way. A verdict this machine reached and could not post is posted, not asked for again. Whatever
cannot be read, fetched or asked raises a CmemError that says so: a review that did not run is exit 3
and never sets a status.
"""
import re
from dataclasses import dataclass

from . import (CmemError, briefing, calibration, carrying, changes, context, gh, gitio, handoff, history, judging, jury,
               lessons, parking, paths, pieces, proving, records, remembered, routing, staging, steps, verdicts)
from .secrets import SECRET, has_secret

FIELDS = "number,title,body,url,state,isDraft,author,baseRefName,headRefName,headRefOid,labels,isCrossRepository"
VERDICTS = ("success", "failure", "error")  # a pending status is no verdict
_SHA = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")


@dataclass
class Options:
    publish: bool = False   # set the status and post the comment
    force: bool = False     # review a head that already has a status
    every: bool = False     # one of a queue (--all): then even force never asks again about a blocked change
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
                                     calibration=calibration.points(cfg.review), base=base, mode=opts.mode)
            state = pr["state"]
        except (KeyError, TypeError, ValueError) as exc:
            raise gh.GhError(f"gh gave an unexpected answer for the pull request: {type(exc).__name__} {exc}") from None
        if not isinstance(sha, str) or not _SHA.fullmatch(sha):
            raise gh.GhError(f"gh gave an unexpected head for PR #{number}: {sha!r}")
        if state != "OPEN":
            raise CmemError(f"PR #{number} is {str(state).lower()}, so there is nothing to review", exit_code=2)
        labelled, lifted = parking.labelled(pr), False
        if not opts.force or opts.every:
            had = _verdict(slug, cfg, sha, result)
            if opts.force and had and (not verdicts.blocked(had) or history.settled(slug, number, sha)):
                had = None
            parked = bool(had) and had["state"] != "success" and parking.was(had["description"])
            lifted = parked and not labelled
            if lifted:
                result.notes.append(f"The label `{parking.LABEL}` was removed, so this head is reviewed again.")
            elif had:
                result.outcome, result.already = ("pass" if had["state"] == "success" else "fail"), True
                result.reason = (f"this head already has a {verdicts.CONTEXT} status ({had['state']}: "
                                 f"{had['description']}); --force reviews it again")
                if parked:
                    result.reason = (f"this pull request is parked ({had['description']}); remove the label "
                                     f"`{parking.LABEL}` or push a new commit to put it back in the queue")
                remembered.keep(args, result)
                return result
            elif labelled and not opts.force:
                result.notes.append("A new commit arrived on a parked pull request, so it is back in the queue.")
    with steps.step(args, opts.label + "diff"):
        start = _fetch(repo, pr)
        diff = paths.diff(repo, start, sha)
        files = paths.split_diff(diff)
        names = list(dict.fromkeys(item.path for item in files))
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
        barred = paths.forbidden_gate(dict.fromkeys([*names, *(item.old_path for item in files)]), cfg.paths.forbidden)
        if barred:  # a moved file is changed under its old name too
            result.outcome, result.reason = "fail", "no model was asked: " + "; ".join(barred)
            _publish(args, cfg, run, result, opts, hosted=False, labelled=labelled)
            return result
    mine = None if opts.force and not opts.every else remembered.last(slug, number, result.diff_hash)
    if mine and mine["blocking"] and history.settled(slug, number, mine["repeat_of"] or mine["sha"]):
        mine = None  # every finding that blocked it was fixed or dismissed since
    if mine and mine["sha"] == sha and _stands(mine, cfg) and not (opts.force and not mine["blocking"]):
        result.outcome, result.reason, result.parked = mine["outcome"], mine["reason"], mine["parked"]
        result.again, result.repeat_of = mine, mine["repeat_of"] or sha
        result.earlier = history.listed(slug, number, result.repeat_of)
        result.notes.append("This head was reviewed by an earlier run on this machine, so nobody was asked again. "
                            "`--force` reviews it again.")
        _publish(args, cfg, run, result, opts, hosted=not result.parked, labelled=labelled)
        return result
    if not opts.force or opts.every:
        with steps.step(args, opts.label + "carry") as step:
            old, said = _earlier(repo, slug, cfg, run, result, start, mine, labelled)
            if opts.force and said == "pass" or lifted and said == "fail":
                old = ""
            if not old:
                step.skip("no earlier head has a verdict on this same change")
        if old and said == "fail":
            result.outcome, result.repeat_of = "fail", old
            result.reason = f"a blocking finding is open on this same change, reviewed on {old[:12]}"
            result.again = mine if mine and mine["blocking"] else {
                "sha": old, "blocking": True, "posted": False, "pieces": {}, "records": {}}
            result.earlier = history.listed(slug, number, old)
            result.parked = result.reason if labelled else ""  # the label stays until the change is another one
            result.notes.append("This head changes the lines that were reviewed there, so nobody was asked again. "
                                f"Change them, `--dismiss` the finding, or run `review {number} --force`.")
            _publish(args, cfg, run, result, opts, hosted=False, labelled=labelled)
            return result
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
            remembered.keep(args, result)
            with steps.step(args, opts.label + "publish"):  # pr --split has told the pull request where it went
                gh.set_status(slug, sha, verdicts.CONTEXT, result.state, verdicts.describe(result))
                result.published = True
            return result
        result.notes.append(f"This pull request is over the size limit and was not split ({made.why}), so it was "
                            "reviewed here.")
    with steps.step(args, opts.label + "brief"):
        rules = context.load(repo, f"origin/{base}", list(cfg.review.context_files), cfg.review.context_chars,
                             about=names)
        threads, cut = briefing.threads(slug, number)
        learned = lessons.find(title, names, cfg.review.lesson_projects)
        result.rules, result.lessons, result.threads = rules.to_dict(), learned.to_dict(), len(threads)
        subject = judging.Subject(
            pr_text=briefing.pr_text(title, pr.get("body")), diff=_sent(repo, cfg, start, sha, diff, result),
            stat=gitio.diff_stat(repo, start, sha), names=names, pairs=list(cfg.split.pairs),
            file_map=lambda: pieces.file_map(names, lambda name: _start(repo, sha, name)),
            checks=_checks(slug, sha), rules=rules.text(), lessons=learned.text(), threads=threads, threads_cut=cut,
            flagged=briefing.flagged_text(paths.groups(names, flagged=list(cfg.paths.flagged))["flagged"]),
            passed={} if opts.force else remembered.piece_passes(slug, number))
        args.detail.setdefault("diff_sizes", {})[str(number)] = len(subject.diff.encode("utf-8", "surrogateescape"))
    with steps.step(args, opts.label + "earlier findings"):
        result.earlier = history.earlier(run, repo, slug, number, sha, diff)
    with steps.step(args, opts.label + "route"):
        summary = subject.pr_text + "\n\nChanged files:\n" + "\n".join(names[:200])
        route = routing.route(run, cfg, cfg.review.author, summary,
                              {"title": title, "paths": names, "bytes": len(diff.encode("utf-8", "surrogateescape"))})
        result.routed_by = route.routed_by
    with steps.step(args, opts.label + "review") as step:
        try:
            with proving.Prover(run, cfg, repo, slug, number, sha, fork=bool(pr.get("isCrossRepository"))) as proof:
                outcome = judging.judge(run, cfg, route.order, subject, result.earlier, _recorder(args, result, run),
                                        proof.prove, _misses(args, result))
        except judging.Unanswered as stop:  # asked every hour for ever, unless it is parked
            silent = parking.silent_runs(slug, number, sha, args.detail.get("reviews") or [])
            if silent < cfg.review.max_silent_runs:
                raise
            outcome = judging.Outcome(judging.UNSURE, f"no reviewer answered {silent} runs in a row", [])
            result.notes.append(f"This run: {stop}")
        result.outcome, result.reason, result.rounds = outcome.decision, outcome.reason, outcome.rounds
        result.pieces, result.reused, result.piece_passes = outcome.pieces, outcome.reused, outcome.passes
        result.heads = parking.heads(slug, number, sha)
        result.parked = parking.due(cfg, result, result.heads)
        if result.exit_code:
            step.fail(result.parked and f"parked: {result.parked}" or result.reason)
    _publish(args, cfg, run, result, opts, hosted=not result.parked, labelled=labelled)
    return result


def _verdict(slug, cfg, sha, result) -> dict | None:
    """The newest cmem-push/review verdict on the head that `stage` would trust, or None. A newer one set by
    anyone else is passed over and named in the notes: stage would never land on it, so it is no review."""
    trust, passed = staging.Trust(slug, cfg.review.trusted_reviewers), []
    for status in gh.statuses(slug, sha):  # newest first
        if status["context"] != verdicts.CONTEXT or status["state"] not in VERDICTS:
            continue
        if trust(status["creator"]):
            return status
        who = status["creator"] or "an unknown account"
        if who not in passed:
            passed.append(who)
    if passed:
        result.notes.append(f"A {verdicts.CONTEXT} status on this head set by {', '.join(passed)} was not counted: "
                            "`stage` trusts only an admin of the repo or a login in review.trusted_reviewers, so "
                            "this head was reviewed.")
    return None


def _publish(args, cfg, run, result, opts, hosted=True, labelled=False) -> None:
    """Post the verdict. A parked pull request gets its label and record first, so a status that says
    parked is never on a pull request without the label; one that is back in the queue loses the label."""
    kept = remembered.keep(args, result)  # before anything is posted: a post that fails costs no second review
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
        kept["posted"] = True
    elif opts.comment and not kept["posted"]:  # the same report is not posted twice
        with steps.step(args, opts.label + "comment"):
            gh.pr_comment(args.slug, result.number, body)
        kept["posted"] = result.commented = True


def _earlier(repo, slug, cfg, run, result, start, mine, labelled) -> tuple:
    """The verdict another head got for this same change, as (that head, "pass" or "fail"), or ("", "")."""
    blocked = (mine["repeat_of"] or mine["sha"], "fail") if mine and mine["blocking"] and (labelled or not (
        mine["parked"] and mine["posted"])) else None  # a label taken off asks for another review
    if blocked and not mine["posted"]:  # newer than anything GitHub has
        return blocked
    below = gitio.git(repo, "rev-list", "--first-parent", f"--max-count={carrying.HEADS + 1}", f"{start}..{result.sha}")
    found = carrying.find(slug, cfg, run, result.number, result.sha, result.diff_hash, labelled, below.splitlines()[1:])
    if found and found[1] == "fail" and history.settled(slug, result.number, found[0]):
        return "", ""
    return found or blocked or ("", "")


def _stands(mine, cfg) -> bool:
    """Is this remembered verdict on the head still the answer? A pass must meet today's pass mark, held
    against the same number review compares (calibration.py), and a parked head is only reviewed again
    here because a person took its label off."""
    if mine["outcome"] == "pass":
        return calibration.passes(cfg.review, mine["score"])
    return not (mine["parked"] and mine["posted"])


def _recorder(args, result, run):
    """Write each round to the ledger as it ends: one reviews row per review, one findings row per finding."""
    spent = [run.jev_cost]

    def on_round(current) -> None:
        cost, spent[0] = (run.jev_cost - spent[0]) / max(len(current.parts), 1), run.jev_cost
        for part in current.parts:
            review = part.review
            row = records.add_review(args.slug, result.number, result.sha, review.reviewer, current.number, review.model or "",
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
            args.detail.setdefault("reviews", []).append(row)
    return on_round


def _misses(args, result):
    """Write one reviews row, with an error and no findings, for each reviewer asked that gave no review."""
    def on_miss(number, asked) -> None:
        why = f"timed out: {asked['reason']}" if asked["outcome"] == jury.TIMED_OUT else asked["reason"] or "no answer"
        row = records.add_review(args.slug, result.number, result.sha, asked["peer"], number, asked["model"] or "",
                                 result.routed_by, asked["seconds"], error=why, findings=[])
        args.detail.setdefault("reviews", []).append(row)
    return on_miss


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
