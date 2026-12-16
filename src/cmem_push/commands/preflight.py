"""preflight: check staging (or one pull request) against production, write the report and set the
cmem-push/preflight status. The checks themselves are in cmem_push.preflight."""
from pathlib import Path

from .. import CmemError, cli, config, gh, gitio, modes, preflight, steps

CONTEXT = "cmem-push/preflight"


def register(subparsers):
    parser = subparsers.add_parser("preflight", help="check staging against production before a promotion")
    parser.add_argument("--pr", metavar="N", help="check this pull request's head against production")
    parser.add_argument("--from", dest="from_ref", metavar="REF", help="the candidate, with --to: nothing is "
                        "fetched and no status is set")
    parser.add_argument("--to", dest="to_ref", metavar="REF", help="what stands in for production, with --from")
    parser.add_argument("--no-publish", action="store_true", help="check and report, set no status")
    parser.add_argument("--out", metavar="FILE", help="also write the report to this file")
    parser.set_defaults(func=run)


def _usage(message: str) -> CmemError:
    return CmemError(message, exit_code=2)


def _pull_request(args, production: str) -> tuple[str, str]:
    """The head of pull request --pr, fetched, and production as origin has it."""
    if not args.slug:
        raise CmemError("this repo has no GitHub origin, so a pull request cannot be looked up")
    found = gh.pr_view(args.slug, args.pr, "number,state,headRefOid,baseRefName")
    number, head = found.get("number"), str(found.get("headRefOid") or "")
    if str(found.get("state", "")).upper() != "OPEN":
        raise _usage(f"pull request {number} is not open, so there is nothing to check")
    gitio.fetch(args.repo, "origin", production, f"refs/pull/{number}/head")
    if not head or not gitio.ref_exists(args.repo, head):
        raise CmemError(f"pull request {number} moved while it was being fetched; run preflight again")
    return head, f"origin/{production}"


def _fetch(args) -> tuple[str, str]:
    """Bring both sides up to date with origin and name them: (candidate, production)."""
    cfg = args.config
    with steps.step(args, "fetch"):
        if args.pr:
            return _pull_request(args, cfg.production)
        gitio.fetch(args.repo, "origin", cfg.base, cfg.production)
    return f"origin/{cfg.base}", f"origin/{cfg.production}"


def _quiet(args, by_hand: bool) -> str:
    """Why no status may be set, or "". The permission is read before any work: one that cannot be read
    is exit 3 at once, not a surprise after the checks ran."""
    if by_hand:
        return "refs were given by hand"
    if args.no_publish:
        return "--no-publish"
    actor = config.actor()
    return "" if modes.mode(args.slug, actor) == modes.FULL else f"advisory mode ({actor} may not write to {args.slug})"


def run(args) -> int:
    cfg, by_hand = args.config, bool(args.from_ref or args.to_ref)
    if by_hand and (not (args.from_ref and args.to_ref) or args.pr):
        raise _usage("--from and --to go together, and not with --pr")
    if not by_hand and not args.pr and cfg.base == cfg.production:
        raise _usage(f"this repo lands pull requests straight on {cfg.production}, so there is no staging branch "
                     "to check. Name the pull request with --pr N.")
    quiet = _quiet(args, by_hand)
    candidate, production = (args.from_ref, args.to_ref) if by_hand else _fetch(args)
    report = preflight.run_preflight(cfg, candidate, production, merge=bool(args.pr),
                                     step=lambda name: steps.step(args, name))
    head, text, said = gitio.head_sha(args.repo, candidate), report.to_markdown(), preflight.summary(report)
    if args.out:
        try:
            Path(args.out).expanduser().write_text(text, encoding="utf-8")
        except OSError as exc:
            raise CmemError(f"the checks ran, but the report could not be written to {args.out}: {exc.strerror}")
    status, failed = f"not set: {quiet}", None
    if not quiet:
        try:
            with steps.step(args, "status"):
                gh.set_status(args.slug, head, CONTEXT, "success" if report.passed else "failure", said)
            status = "success" if report.passed else "failure"
        except CmemError as exc:  # the report is still given, and the run ends blocked
            status, failed = f"not set: {exc}", exc
    args.detail.update({"from": head, "to": gitio.head_sha(args.repo, production), "passed": report.passed,
                        "blocking": len(report.blocking), "warnings": len(report.warnings), "status": status})
    footer = f"{CONTEXT}: {status}" + (f" on {head[:12]}" if not quiet and not failed else "; nothing was posted")
    cli.emit(args, {**report.to_dict(), "from": head, "to": args.detail["to"], "status": status, "summary": said},
             f"{text}\n{footer}")
    if failed:
        raise failed
    return 0 if report.passed else 1
