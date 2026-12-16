"""preflight: check staging (or one pull request) against production, write the report and set the
cmem-push/preflight status. The checks themselves are in cmem_push.preflight.

preflight --review is the combined review instead: one adversarial review of production..staging that
sets cmem-push/integration on the staging commit it read (cmem_push.integration). It needs models, so
it runs on a person's machine; CI never runs it.
"""
from pathlib import Path

from .. import CmemError, cli, config, gh, gitio, integration, jury, known, modes, preflight, steps

CONTEXT = "cmem-push/preflight"


def register(subparsers):
    parser = subparsers.add_parser("preflight", help="check staging against production before a promotion")
    parser.add_argument("--pr", metavar="N", help="check this pull request's head against production")
    parser.add_argument("--from", dest="from_ref", metavar="REF", help="the candidate, with --to: nothing is "
                        "fetched and no status is set")
    parser.add_argument("--to", dest="to_ref", metavar="REF", help="what stands in for production, with --from")
    parser.add_argument("--no-publish", action="store_true", help="check and report, set no status")
    parser.add_argument("--out", metavar="FILE", help="also write the report to this file")
    parser.add_argument("--review", action="store_true", help="the combined review of staging against production "
                        "instead of the checks; sets cmem-push/integration (needs models)")
    parser.add_argument("--force", action="store_true", help="with --review: ask about every piece again, "
                        "carrying none that an earlier combined review passed")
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


def _issue(entry, passed: bool) -> str:
    return f"#{entry['issue']}" if entry["issue"] else "would file" if passed else "not filed:"


def _combined(args) -> int:
    """preflight --review. The staging commit is pinned once; the review and the status are about it alone."""
    cfg = args.config
    if args.pr or args.from_ref or args.to_ref:
        raise _usage("--review reviews staging against production: it takes no --pr, --from or --to")
    if cfg.base == cfg.production:
        raise _usage(f"this repo lands pull requests straight on {cfg.production}, so there is no staging branch "
                     "to review together; review each pull request instead")
    quiet = _quiet(args, False)
    staged, production = _fetch(args)
    head, base = gitio.head_sha(args.repo, staged), gitio.head_sha(args.repo, production)
    args.run = jury.Run()
    with steps.step(args, "review"):
        found = integration.review(args, cfg, head, base, force=args.force)
    status, failed = "not set: nothing to review" if found["outcome"] == "nothing" else f"not set: {quiet}", None
    try:
        integration.settle(args, found, bool(quiet))
    except CmemError as exc:  # what was found is still reported, no status is set, and the run ends blocked
        status, failed = f"not set: {exc}", exc
        found.update(outcome="blocked", reason=str(exc))
    passed, entries = found["outcome"] == "pass", found["known"]
    said = (f"combined review: {found['outcome']}{f' with {known.count(entries)}' if passed and entries else ''}: "
            f"{found['reason']}")
    if not quiet and not failed and found["outcome"] != "nothing":
        state = "success" if found["outcome"] == "pass" else "failure"
        try:
            with steps.step(args, "status"):
                gh.set_status(args.slug, head, integration.CONTEXT, state, said)
            status = state
        except CmemError as exc:
            status, failed = f"not set: {exc}", exc
    args.detail.update({"from": head, "to": base, "review": True, "outcome": found["outcome"], "status": status,
                        "prs": found["prs"], "pieces": found["pieces"], "jev_cost": args.run.jev_cost,
                        "jev_calls": args.run.jev_calls})
    footer = f"{integration.CONTEXT}: {status}" + (f" on {head[:12]}" if status in ("success", "failure") else "")
    shared = "; ".join(f"{path}: {', '.join(f'#{n}' for n in numbers)}" for path, numbers in found["overlap"].items())
    findings = [f"  [{item['severity']}] {item['text']}"
                + (f" ({item['state']}: {item['why']})" if item["state"] else "")
                + (f" (harm: {item['harm']})" if item.get("harm") else "")
                for one in found["rounds"] for item in one["findings"]]
    counted = found["pieces"]
    lines = [said, f"pieces: {counted['asked']} asked, {counted['carried']} carried from an earlier combined review, "
             f"{counted['total']} in all" + (" (--force carries none)" if args.force else ""), *findings,
             *(f"known: {_issue(entry, passed)} {entry['text']} ({entry['why']})" for entry in entries),
             f"pull requests: {', '.join(f'#{n}' for n in found['prs']) or 'none found'}",
             f"shared files: {shared}" if shared else "no two of them share a file, so promote does not need this "
             "status", *(f"note: {note}" for note in found["notes"]), footer]
    cli.emit(args, {**found, "from": head, "to": base, "status": status}, "\n".join(lines))
    if failed:
        raise failed
    return 0 if found["outcome"] in ("pass", "nothing") else 1


def run(args) -> int:
    if args.review:
        return _combined(args)
    if args.force:
        raise _usage("--force goes with --review: it asks about every piece of the combined review again")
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
