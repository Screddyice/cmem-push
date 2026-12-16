"""review: adversarial review of a pull request, with a merge score."""
import dataclasses

from .. import CmemError, cli, config, modes, pullreview, records, reviewing, steps


def register(subparsers):
    parser = subparsers.add_parser("review", help="adversarial review of a pull request, with a merge score")
    parser.add_argument("pr", nargs="?", help="PR number, branch or URL (default: the PR of the current branch)")
    parser.add_argument("--force", action="store_true",
                        help="review a head again that already has a cmem-push/review status")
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
    if args.dismiss:
        return _dismiss(args, *args.dismiss)
    ref = args.pr or args.branch
    if not ref:
        raise CmemError("name a pull request: HEAD is detached, so there is no current branch to look up", exit_code=2)
    actor = config.actor()
    mode = modes.mode(args.slug, actor)
    quiet = "--no-publish" if args.no_publish else "" if mode == modes.FULL else \
        f"advisory mode: {actor} cannot write to {args.slug}"
    opts = pullreview.Options(publish=not quiet, force=args.force, comment=args.comment and mode != modes.FULL,
                              mode=mode, why_quiet=quiet)
    models = reviewing.Run()
    try:
        result = pullreview.review_pull(args, args.config, models, ref, opts)
    finally:  # what the run learned about its models is kept even when the review could not finish
        args.detail["run"] = dataclasses.asdict(models)
    args.detail["pulls"] = [{"pr": result.number, "sha": result.sha, "outcome": result.outcome, "score": result.score,
                             "carried_from": result.carried_from, "records": result.records}]
    cli.emit(args, {**result.to_dict(), "run": args.detail["run"]}, _text(args, result, quiet))
    return result.exit_code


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
    if not result.already:
        commented = args.comment and not result.published and "advisory" in quiet
        lines.append("the status was set and the comment posted" if result.published else
                     f"no status was set ({quiet}); the report was posted as one comment" if commented else
                     f"nothing was posted ({quiet})")
    return "\n".join([*lines, steps.render(args)])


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
