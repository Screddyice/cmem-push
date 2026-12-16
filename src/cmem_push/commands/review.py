"""review: adversarial review of a pull request, with a merge score.

    cmem-push review [PR]     one pull request (default: the one of the current branch)
    cmem-push review --all    every open pull request into the base branch, each on its own

With --all a pull request that cannot be reviewed (exit 3 for it alone) stops no other one. The run
ends 3 when any could not be reviewed, else 1 when one reviewed in this run did not pass, else 0. A
pull request whose head already has a verdict is listed and does not change how the run ends.
"""
import dataclasses
import os

from .. import CmemError, cli, config, gh, modes, pullreview, records, reviewing, staging, steps


def register(subparsers):
    parser = subparsers.add_parser("review", help="adversarial review of a pull request, with a merge score")
    parser.add_argument("pr", nargs="?", help="PR number, branch or URL (default: the PR of the current branch)")
    parser.add_argument("--all", action="store_true", help="review every open pull request into the base branch")
    parser.add_argument("--force", action="store_true",
                        help="review a head again that already has a verdict (with --all: not one with an open "
                             "blocking finding on the same change)")
    quiet = parser.add_mutually_exclusive_group()
    quiet.add_argument("--no-publish", action="store_true",
                       help="compute and record, but set no status and post no comment")
    quiet.add_argument("--comment", action="store_true",
                       help="in advisory mode, post the report as one PR comment")
    parser.add_argument("--dismiss", nargs=2, metavar=("ID", "WHY"),
                        help="mark one finding in the ledger as dismissed, with the reason")
    parser.set_defaults(func=run)


def run(args) -> int:
    if not args.slug:
        raise CmemError("this repo has no GitHub origin, so it has no pull request to review", exit_code=2)
    if args.all and (args.pr or args.dismiss):
        raise CmemError("--all reviews every open pull request: it takes no pull request and no --dismiss", exit_code=2)
    if args.dismiss:
        return _dismiss(args, *args.dismiss)
    ref = args.pr or args.branch
    if not ref and not args.all:
        raise CmemError("name a pull request: HEAD is detached, so there is no current branch to look up", exit_code=2)
    actor = config.actor()
    mode = modes.mode(args.slug, actor)
    quiet = "--no-publish" if args.no_publish else "" if mode == modes.FULL else \
        f"advisory mode: {actor} cannot write to {args.slug}"
    opts = pullreview.Options(publish=not quiet, force=args.force, comment=args.comment and mode != modes.FULL,
                              mode=mode, why_quiet=quiet, every=args.all)
    models = reviewing.Run()  # one for the whole command: a model skipped for one pull request stays skipped
    started = os.environ.get("CMEM_PUSH_SCHEDULED") == "1" or os.environ.get("GITHUB_EVENT_NAME") == "schedule"
    # What bench and policy read of this run. nothing_to_do and what the models cost are set as it ends.
    args.detail.update(scheduled=started, dry_run=args.no_publish, nothing_to_do=False, pulls=[], diff_sizes={})
    if args.all:
        base = args.config.base
        listed = sorted(gh.pr_list(args.slug, base=base, fields="number,title,isDraft"), key=lambda pr: pr["number"])
        found = _each(args, models, opts, quiet, listed)
        found["lines"].append(_totals(found) if listed else f"no open pull request into {base}")
        args.detail["nothing_to_do"] = not found["blocked"] and not any(map(_worked, found["results"]))
        cli.emit(args, {"all": True, "base": base, **_shown(found), "run": dataclasses.asdict(models)},
                 "\n".join([*found["lines"], steps.render(args)]))
        return _code(found)
    try:
        result = pullreview.review_pull(args, args.config, models, ref, opts)
    finally:  # what the run learned about its models is kept even when the review could not finish
        _models(args, models)
    args.detail["nothing_to_do"] = not _worked(result)
    data, lines, code = result.to_dict(), [_text(args, result, quiet)], result.exit_code
    if result.split:  # the parts of the stack are reviewed instead, each on its own
        parts = _each(args, models, opts, quiet, [{"number": number} for number in result.split], seen={result.number})
        data["parts"], code = _shown(parts), _code(parts)
        lines += [*parts["lines"], _totals(parts)]
    cli.emit(args, {**data, "run": dataclasses.asdict(models)}, "\n".join([*lines, steps.render(args)]))
    return code


def _each(args, models, opts, quiet, listed, seen=()) -> dict:
    """Review each listed pull request on its own. One that cannot be reviewed stops no other, and a
    stack made of one of them is reviewed right after it."""
    results, skipped, blocked, lines = [], [], [], []
    queue, seen = list(listed), set(seen)
    try:
        while queue:
            pr = queue.pop(0)
            number = pr["number"]
            if number in seen:
                continue
            seen.add(number)
            # A later part of a stack of ours is a draft until stage lands it, so it is reviewed all the same.
            if pr.get("isDraft") and not staging.split_draft(gh.pr_view(args.slug, number, staging.OWN_FIELDS)):
                skipped.append({"pr": number, "why": "it is a draft"})
                continue
            try:
                one = pullreview.review_pull(args, args.config, models, str(number),
                                             dataclasses.replace(opts, label=f"#{number} "))
            except CmemError as stop:  # this pull request alone; the others are still reviewed
                (skipped if stop.exit_code == 2 else blocked).append(
                    {"pr": number, **({"why": str(stop)} if stop.exit_code == 2 else {"error": str(stop)})})
                continue
            results.append(one)
            lines.append(_text(args, one, quiet))
            queue[:0] = [{"number": part} for part in one.split]  # a draft part is still reviewed: it was named
    finally:
        _models(args, models)
    lines += [f"PR #{entry['pr']}: skipped ({entry['why']})" for entry in skipped]
    lines += [f"PR #{entry['pr']}: could not be reviewed: {entry['error']}" for entry in blocked]
    return {"results": results, "skipped": skipped, "blocked": blocked, "lines": lines}


def _models(args, models) -> None:
    """Put the run's facts about its models in the ledger detail, and the size of the diff when there was one."""
    args.detail.update(dataclasses.asdict(models))
    sizes = list(args.detail["diff_sizes"].values())
    args.detail.pop("diff_bytes", None)
    if len(sizes) == 1:  # with several pull requests a timeout could not be put down to one size
        args.detail["diff_bytes"] = sizes[0]


def _worked(one) -> bool:
    """Was there something to do for this pull request: a review, a split, or a verdict still to be posted?"""
    return bool(one.rounds or one.published or one.commented)


def _fresh(found) -> list:
    """The pull requests that got their verdict in this run: not one that had it before, not one that was split."""
    return [one for one in found["results"] if not (one.already or one.repeat_of or one.split)]


def _code(found) -> int:
    return 3 if found["blocked"] else 1 if any(one.exit_code for one in _fresh(found)) else 0


def _shown(found) -> dict:
    return {"pulls": [one.to_dict() for one in found["results"]], "skipped": found["skipped"], "blocked": found["blocked"]}


def _totals(found) -> str:
    fresh, results = _fresh(found), found["results"]
    had, split = sum(one.already for one in results), sum(bool(one.split) for one in results)
    again = sum(bool(one.repeat_of) for one in results)
    return (f"{len(fresh)} reviewed, {had} already had a status, "
            + (f"{again} not asked about again, " if again else "") + (f"{split} split into a stack, " if split else "")
            + f"{len(found['skipped'])} skipped, {len(found['blocked'])} could not be reviewed")


def _text(args, result, quiet) -> str:
    lines = [f"PR #{result.number} {result.title} ({result.sha[:12]} into {result.base}): "
             f"{'passed' if result.exit_code == 0 else 'not passed'}", result.reason]
    for current in result.rounds:
        for part in current.parts:
            blocking = sum(item.severity == "blocking" for item in part.items)
            where = f"round {current.number}" + (f", piece {part.index} of {part.total}" if part.total else "")
            lines.append(f"{where}: {part.review.reviewer} ({part.review.model or 'default model'}) "
                         f"score {part.score:.2f}, {blocking} blocking, {len(part.items) - blocking} minor")
    lines += [f"  {item.label()}" for item in result.items]
    if result.parked:
        lines.append(("parked: " if result.published else "it would be parked: ") + result.parked)
    if not result.already and not result.split:
        lines.append("the status was set and the comment posted" if result.published else
                     f"no status was set ({quiet}); the report was posted as one comment" if result.commented else
                     f"nothing was posted ({quiet})")
    return "\n".join(lines)


def _dismiss(args, ident, why) -> int:
    """review --dismiss ID "why": one finding of this repo, by its id. Only the ledger changes."""
    if not ident.isdigit():
        raise CmemError(f"a finding id is a whole number, not {ident!r}", exit_code=2)
    if not why.strip():
        raise CmemError("say why the finding is dismissed", exit_code=2)
    found = next(((row, f) for row in records.reviews(args.slug) for f in row["findings"] if f["id"] == int(ident)), None)
    if found is None:  # the id must belong to this repo: nothing in another repo's history is touched
        raise CmemError(f"no finding {ident} in the ledger for {args.slug}", exit_code=2)
    row, finding = found
    records.set_finding_outcome(finding["id"], "dismissed", why.strip())
    data = {"id": finding["id"], "pr": row["pr"], "severity": finding["severity"], "text": finding["text"],
            "why": why.strip()}
    args.detail["dismissed"] = data["id"]
    cli.emit(args, {"dismissed": data}, f"finding {ident} of PR #{row['pr']} is dismissed: {finding['text']}\n"
             f"The status on the head is unchanged. `cmem-push review {row['pr']} --force` reviews it again with "
             "this on record.")
    return 0
