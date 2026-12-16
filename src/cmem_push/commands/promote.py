"""promote: move production to the staging commit that passed every check, and to no other commit."""
from datetime import datetime, timezone

from .. import CmemError, backup, cli, config, gh, gitio, modes, promotion, staged, staging, steps


def register(subparsers):
    parser = subparsers.add_parser("promote", help="move production to the staging commit that passed every check")
    parser.add_argument("--dry-run", action="store_true", help="check everything and say what would move; change nothing")
    parser.add_argument("--manual", action="store_true",
                        help="promote by hand, outside the schedule; only an admin of the repo may")
    parser.set_defaults(func=run)


def _allowed(args) -> None:
    """The schedule promotes on its own. A person promotes only as an admin who says --manual."""
    actor = config.actor()
    if args.manual:
        level = modes.permission(args.slug, actor)
        if level != "admin":
            raise CmemError(f"a manual promotion is for an admin of {args.slug}: {actor} has {level}. Nothing was changed.")
    elif not staging.scheduled():
        raise CmemError("promote runs on the schedule. To promote by hand, an admin runs it with --manual. "
                        "Nothing was changed.")
    else:
        modes.require_full(args.slug, actor, "promote")


def _preflight():
    """preflight belongs to another module and is loaded only here. Without it nothing is promoted."""
    try:
        from .. import preflight
        return preflight.run_preflight
    except (ImportError, AttributeError) as missing:
        raise CmemError(f"promote needs preflight, and it could not be loaded: {missing}. Nothing was changed.") from None


def render(found: dict) -> str:
    base, production = found["base"], found["production"]
    lines = [f"will not promote: {reason}" for reason in found["refused"]]
    for key, said in (("would_promote", "would promote"), ("promoted", "promoted")):
        move = found[key]
        if move:
            lines.append(f"{said} {production} from {move['from'][:8]} to {move['to'][:8]} "
                         f"({move['commits']} commit{'s' * (move['commits'] != 1)})")
    if found["prs"]:
        lines.append(f"takes {', '.join(f'#{number}' for number in found['prs'])} to {production}" + (
            "" if found["overlap"] else "; no two of them touch the same file, so no combined review is needed"))
    if found["combined"] and not found["refused"]:
        lines.append(found["combined"])
    if found["would_run"]:
        lines.append("would also run: " + ", ".join(found["would_run"]))
    if found["backup"]:
        lines.append(f"backed up the production database to {found['backup']}")
    if found["tag"]:
        lines.append(f"tagged {found['promoted']['to'][:8]} as {found['tag']}")
    if found["ran"]:
        lines.append("ran: " + ", ".join(found["ran"]))
    if found["after"]:
        lines.append(found["after"])
    if found["issues"]:
        lines.append("issues named by these pull requests: " + ", ".join(
            f"#{issue['number']} {'still open' if issue['state'] == 'open' else issue['state']}" for issue in found["issues"]))
    lines += [f"production moved, but {failed}" for failed in found["failed"]]
    if found["nothing"]:
        lines.append(f"nothing to promote: {found['nothing']}")
    return "\n".join(lines + [f"warning: {warning}" for warning in found["warnings"]]) or f"{base} to {production}"


def _back_up(args, found: dict, database, now, sha: str) -> None:
    if database:
        with steps.step(args, "back up"):
            found["backup"] = str(backup.make(database, args.slug, f"{now:%Y%m%d-%H%M%S}-{sha[:8]}"))


def _tag(args, found: dict, name: str, sha: str) -> None:
    if name:
        with steps.step(args, "tag") as step:
            try:
                gitio.push(args.repo, f"{sha}:refs/tags/{name}")  # git refuses a tag that is already there
                found["tag"] = name
            except gitio.GitError as failed:
                found["failed"].append(f"the tag {name} could not be pushed: {failed}")
                step.fail(found["failed"][-1])


def _deploy(args, found: dict, sha: str) -> int:
    """The production commands on the promoted commit. Returns the exit code."""
    args.detail["deployed"] = {"sha": sha, "ok": False}
    try:
        state, wrong, ran = staged.sequence(args, sha, promotion.commands(args.config))
    except CmemError as failed:
        state, wrong, ran = "error", f"its commands could not run: {failed}", {}
    found["ran"], found["after"] = list(ran), ran.get("promote.after", "").strip()
    if wrong:
        found["failed"].append(wrong)
    args.detail["deployed"]["ok"] = state == "success"
    return staged.EXIT[state] or (1 if found["failed"] else 0)


def run(args) -> int:
    if not args.slug:
        raise CmemError("promote needs a repo whose origin is on GitHub (owner/name)", exit_code=2)
    cfg, slug, repo, dry = args.config, args.slug, args.repo, args.dry_run
    args.detail.update(dry_run=bool(dry))  # bench reads this, nothing_to_do, and scheduled (set by cli)
    found = {"repo": slug, "base": cfg.base, "production": cfg.production, "dry_run": bool(dry),
             "manual": bool(args.manual), "nothing": "", "refused": [], "would_promote": None, "promoted": None,
             "preflight": None, "prs": [], "overlap": {}, "combined": "", "issues": [], "would_run": [], "backup": "", "tag": "",
             "ran": [], "after": "", "failed": [], "warnings": []}

    def done(code: int) -> int:
        args.detail.update({key: found[key] for key in ("refused", "promoted", "manual", "backup", "tag", "failed",
                                                        "ran", "prs")},
                           nothing_to_do=bool(found["nothing"]))
        cli.emit(args, found, render(found))
        return code

    if cfg.base == cfg.production:
        found["nothing"] = (f"this repo has one branch ({cfg.production}), so a merged pull request is already "
                            "in production")
        return done(0)
    if not dry:
        _allowed(args)
    with steps.step(args, "read"):
        candidate, production = promotion.pin(repo, cfg)
        same = candidate == production
        if not same:
            trust = staging.Trust(slug, cfg.review.trusted_reviewers, cfg.stage.ci_account)
            found["refused"] = promotion.why_not(repo, slug, cfg, candidate, production, trust)
            changed, loose = promotion.cargo(repo, slug, production, candidate)
            found["prs"], found["overlap"] = sorted(changed), promotion.overlap(changed, promotion.ignored(cfg))
            reasons, found["combined"] = promotion.combined(slug, candidate, found["overlap"], trust)
            found["refused"] += reasons
            if loose:
                found["warnings"].append(f"no merged pull request was found for {len(loose)} commit{'s' * (len(loose) > 1)} "
                                         f"on {cfg.base}: {', '.join(sha[:8] for sha in loose)}")
    after, now = [name for name, _ in promotion.commands(cfg)], datetime.now(timezone.utc)
    if same and after and promotion.unfinished(slug, candidate):
        found["warnings"].append(f"the promotion to {candidate[:8]} was not finished, so its commands "
                                 + ("would run" if dry else "ran") + " again")
        database = backup.database(cfg)
        if dry:
            found["would_run"] = ["database backup"] * bool(database) + after
            return done(0)
        _back_up(args, found, database, now, candidate)
        return done(_deploy(args, found, candidate))
    if same:
        found["nothing"] = f"{cfg.base} and {cfg.production} are the same commit ({candidate[:8]})"
        return done(0)
    if found["refused"]:
        return done(1)
    run_preflight, database, tag = _preflight(), backup.database(cfg), now.strftime(cfg.promote.tag)
    with steps.step(args, "preflight") as step:
        report = run_preflight(cfg, candidate, production)
        found["preflight"] = report.to_dict()
        found["warnings"] += [f"preflight: {warning}" for warning in report.warnings]
        if not report.passed:
            found["refused"] = [f"preflight: {item}" for item in report.blocking] or ["preflight did not pass"]
            step.fail(found["refused"][0])
        if not dry:
            gh.set_status(slug, candidate, staging.PREFLIGHT, "success" if report.passed else "failure",
                          f"{cfg.base} can go to {cfg.production}" if report.passed
                          else (report.blocking or ["preflight did not pass"])[0])
    found["refused"] = found["refused"] or promotion.moved(repo, cfg, candidate, production)
    if found["refused"]:
        return done(1)
    move = {"from": production, "to": candidate, "commits": promotion.count(repo, production, candidate)}
    if dry:
        found["would_promote"] = move
        found["would_run"] = ["database backup"] * bool(database) + ["tag"] * bool(tag) + after
        return done(0)
    _back_up(args, found, database, now, production)
    # Written down as not finished before the push: if that fails and production moved all the same, or a
    # command after it fails, the next run sees this and runs the production commands.
    args.detail["deployed"] = {"sha": candidate, "ok": False}
    with steps.step(args, "move production"):  # the exact commit, and only if production is still where it was
        gitio.push(repo, f"{candidate}:refs/heads/{cfg.production}", lease=f"refs/heads/{cfg.production}:{production}")
    found["promoted"] = args.detail["promoted"] = move  # from here on production has moved, whatever fails
    _tag(args, found, tag, candidate)
    code = _deploy(args, found, candidate)
    if found["prs"]:
        with steps.step(args, "issues") as step:
            try:
                found["issues"] = promotion.issues(slug, found["prs"])
            except gh.GhError as failed:  # production has moved, and this is only a list
                found["warnings"].append(f"the issues these pull requests named could not be read: {failed}")
                step.skip(found["warnings"][-1])
    return done(code)
