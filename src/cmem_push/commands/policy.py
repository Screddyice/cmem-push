"""policy: what the measurements recommend, with the evidence behind each answer.

    cmem-push policy

It reads the eval results, the live reviews and the review runs in the ledger. It never edits the
config, never merges and never closes anything. With too little data an answer is "not enough
data" with the count it has and the count it needs.
"""
import json

from .. import benchreview, cli, evalstats, ledger, policy, policymarks, records

READ = 1_000_000  # more review runs than a ledger holds


def register(subparsers):
    parser = subparsers.add_parser("policy", help="what the measurements recommend; it changes nothing")
    parser.set_defaults(func=run)


def run(args) -> int:
    settings, repo = args.config, args.slug or str(args.repo)
    detail = policy.measured(settings)  # everyone the ledger has measured
    ranking = policy.rank(settings, None, list(detail), None)
    ranked = sum(entry["status"] == policy.RANKED for entry in detail.values())
    reviewers = {"enough": ranking is not None, "order": ranking.order if ranking else None,
                 "basis": ranking.basis if ranking else None, "ranked": ranked, "needed": 2, "detail": detail}
    points = settings["review"]["calibration"]
    marks = policymarks.thresholds(settings["policy"], evalstats.latest(records.eval_results(suite="review")),
                                   settings["review"]["threshold"], points)
    runs = records.eval_runs(suite="review")
    calibrated = {**policymarks.calibration(settings["policy"], records.eval_results(run_id=runs[-1]["id"]) if runs else []),
                  "eval_run": runs[-1]["id"] if runs else None, "configured": points}
    sizes = benchreview.by_size(records.reviews(repo), ledger.recent_runs(READ, command="review", repo=repo))
    limit = {**policymarks.size_limit(settings["policy"], sizes["sizes"]),
             "configured": {key: settings["limits"][key] for key in ("diff_bytes", "piece_bytes")}}
    mark = settings["review"]["threshold"]
    later = policymarks.rounds(settings["policy"], benchreview.round_payoff(records.reviews(repo), mark, points))
    solvers = policymarks.solvers(settings["policy"], records.resolutions())
    data = {"repo": repo, "changes": "nothing", "reviewers": reviewers, "threshold": marks, "calibration": calibrated,
            "size_limit": limit,
            "rounds": later, "solvers": solvers}
    lines = [f"{repo}: what the measurements recommend. Nothing is changed.", "", *_order(reviewers), "",
             *_marks(marks, settings["policy"]), "", *_calibration(calibrated), "", *_limit(limit), "", *_rounds(later, mark), "", *_solvers(solvers)]
    cli.emit(args, data, "\n".join(lines))
    return 0


def _of(part: int, whole: int) -> str:
    return f"{part}/{whole} ({part / whole:.0%})" if whole else f"{part}/{whole}"


def _reviewer(name: str, got: dict) -> str:
    if got["status"] == policy.TOO_FEW:
        return f"  {name:<10}not enough data: {got['why']}"  # too few cases, or none of one kind
    seconds = "-" if got["median_seconds"] is None else f"{got['median_seconds']:.1f}s"
    line = (f"  {name:<10}utility {got['utility']:.2f}  catch {got['caught']}/{got['defects']}  false alarms "
            f"{got['false_alarms']}/{got['clean']}  median {seconds}  errors {_of(got['errors'], got['asked'])}")
    return line + ("" if got["status"] == policy.RANKED else f"  not ranked: {got['status']}")


def _order(reviewers: dict) -> list[str]:
    if not reviewers["detail"]:
        return ["reviewer order: not enough data: no reviewer has been measured; run `cmem-push eval review`"]
    head = ([f"recommended order: {', '.join(reviewers['order'])}", f"  {reviewers['basis']}"] if reviewers["enough"]
            else [f"reviewer order: not enough data: {reviewers['ranked']} of the {reviewers['needed']} ranked "
                  "reviewers an order needs"])
    return head + [_reviewer(name, reviewers["detail"][name]) for name in reviewers["order"] or reviewers["detail"]]


def _marks(marks: dict, settings: dict) -> list[str]:
    if not marks["enough"]:
        return [f"pass mark: not enough data: {marks['defects']} blocking-defect answers and {marks['clean']} clean "
                f"answers, {marks['needed']} of each needed"]
    lines = ["pass mark", "  cut   unsafe passes  clean blocked"]
    lines += [f"  {cut['cut']:.2f}  {_of(cut['unsafe'], marks['defects']):<13}  {_of(cut['clean_blocked'], marks['clean'])}"
              + ("  meets both limits" if cut["meets"] else "") for cut in marks["cuts"]]
    limits = (f"unsafe passes at or under {settings['max_unsafe_pass']:.0%} and clean cases blocked at or under "
              f"{settings['max_clean_blocked']:.0%}")
    lines.append(f"  recommended pass mark: {marks['recommended']:.2f}, the lowest cut with {limits}"
                 if marks["recommended"] is not None else
                 f"  no cut meets both limits, so no pass mark is recommended ({limits})")
    now = marks["configured"]
    lines.append(f"  configured pass mark {now['cut']:.2f}: unsafe passes {_of(now['unsafe'], marks['defects'])}, clean "
                 f"blocked {_of(now['clean_blocked'], marks['clean'])}" + ("" if now["meets"] else "; over a limit"))
    return lines


def _calibration(found: dict) -> list[str]:
    now = ("  configured review.calibration: " + json.dumps(found["configured"]) if found["configured"] else
           "  configured review.calibration: none, so the raw score is what is compared")
    if found["eval_run"] is None:
        return ["calibration: not enough data: no review eval run is recorded; run `cmem-push eval review`", now]
    lines = [f"calibration (eval run {found['eval_run']}, {found['cases']} scored answers; a case is safe when it is "
             "clean or a minor defect)", "  raw cut  cases  safe  share safe, (safe + 1) / (cases + 2)"]
    lines += [f"  {row['cut']:.2f}     {row['cases']:<5}  {row['safe']:<4}  "
              + ("-, no case" if row["share"] is None else f"{row['share']:.2f}") for row in found["rows"]]
    if not found["enough"]:
        lines.append(f"  not enough data: {found['safe']} safe and {found['unsafe']} unsafe scored answers, "
                     f"{found['needed']} of each needed, so no review.calibration is recommended")
    elif found["recommended"] is None:
        lines.append("  no cut has a case, so no review.calibration is recommended")
    else:
        lines += ["  ready to paste: " + json.dumps({"calibration": found["recommended"]})[1:-1],
                  "  each point is rounded down and is no higher than the share at any higher cut that holds an "
                  "unsafe case; a higher cut whose cases were all safe lowers nothing"]
    return lines + [now]


def _limit(limit: dict) -> list[str]:
    now = limit["configured"]
    configured = f"  configured: limits.diff_bytes {now['diff_bytes']:,}, limits.piece_bytes {now['piece_bytes']:,}"
    if not limit["enough"]:
        return [f"size limit: not enough data: {limit['asked']} asks at a known diff size in bands of "
                f"{policymarks.MIN_BAND} or more, {limit['needed']} needed", configured]
    line = f"at least {policymarks.ANSWERED:.0%} of the asks were answered"
    lines = ["size limit: no limit seen: at every size measured, " + line] if limit["no_limit_seen"] else [
        f"recommended size limit: {limit['recommended']:,} bytes, the largest size at which {line}"
        if limit["recommended"] else f"size limit: none to recommend: at the smallest size measured, fewer than "
        f"{policymarks.ANSWERED:.0%} of the asks were answered"]
    stop = limit["stopped_at"]
    if stop:
        size = "larger diffs" if stop["up_to"] is None else f"up to {stop['up_to']:,} bytes"
        lines.append(f"  stopped at {size}: {stop['answered']} of {stop['asked']} asks answered ({stop['share']:.0%})")
    return lines + [configured]


def _rounds(later: dict, mark: float) -> list[str]:
    if not later:
        return ["extra rounds: not enough data: no head has had a second round"]
    lines = [f"extra rounds (pass mark {mark:.2f})"]
    for number, got in later.items():
        if got["verdict"] == "pays":
            said = (f"it changed the result on {got['changed']} of {got['heads']} heads ({got['new_blocking']} first "
                    f"blocking findings, {got['changed_decision']} results turned around), "
                    f"{got['seconds_per_change']:.1f}s per change")
        elif got["verdict"] == "never pays":
            said = f"{got['heads']} heads reached it and it changed none, {got['seconds']:.1f}s spent"
        else:
            said = f"{got['heads']} of {got['needed']} heads"
        lines.append(f"  round {number}: {got['verdict']}: {said}")
    return lines


def _solvers(found: dict) -> list[str]:
    if not found["solvers"]:
        return ["solvers: not enough data: no resolution with a solver is recorded"]
    head = (f"solvers: {found['best']} verifies most often" if found["best"] else
            f"solvers: not enough data: no solver has {found['needed']} attempts")
    return [head] + [
        f"  {name:<10}" + (f"{got['verified']} of {got['attempts']} resolutions verified ({got['rate']:.0%})"
                           if got["enough"] else
                           f"not enough data: {got['attempts']} of {found['needed']} attempts ({got['verified']} verified)")
        for name, got in found["solvers"].items()]
