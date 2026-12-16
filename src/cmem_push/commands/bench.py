"""bench: where each run spends its time, and which steps never catch anything.

    cmem-push bench [--since 30d]

It reads this repo's rows in the ledger and changes nothing. Fewer than 20 runs of a command or a
step is printed as "not enough data" with the count it has, never as a clean result.
"""
from datetime import datetime, timezone

from .. import CmemError, benchescapes, benchflow, benchreview, benchstats, cli, gh, gitio, ledger, records

READ = 1_000_000  # more runs than a ledger holds; if it ever fills, the report says what it read


def register(subparsers):
    parser = subparsers.add_parser("bench", help="where the runs spend their time and what never catches anything")
    parser.add_argument("--since", default="30d", metavar="SPAN",
                        help="how far back to read: a number and h, d or w (default 30d)")
    parser.set_defaults(func=run)


def run(args) -> int:
    start = benchstats.since(args.since, datetime.now(timezone.utc))
    repo = args.slug or str(args.repo)
    read = ledger.recent_runs(READ, repo=repo)
    runs = benchstats.window(read, start)
    commands, steps = benchstats.commands(runs), benchstats.steps(runs)
    damaged = benchstats.unreadable_steps(runs)
    review = _review(repo, start, runs, args.config["review"]["threshold"], args.config["review"]["calibration"])
    flow = _flow(args.slug, repo, start, runs)
    flags = benchstats.step_flags(steps) + benchreview.flags(review["reviewers"], review["duplicates"])
    flags += benchflow.flags(flow["scheduled"])
    short = [f"{name}: {got['runs']} of {benchstats.ENOUGH} runs" for name, got in commands.items() if not got["enough"]]
    short += [f"{name}: {got['ran']} of {benchstats.ENOUGH} runs" for name, got in steps.items() if not got["enough"]]
    short += [f"review by {name}: {got['asked']} of {benchstats.ENOUGH} asks"
              for name, got in review["reviewers"].items() if not got["enough"]]
    short += [f"scheduled {name}: {got['scheduled']} of {benchstats.ENOUGH} runs"
              for name, got in flow["scheduled"].items() if not got["enough"]]
    escaped = _escapes(args.repo, args.config, start)
    if escaped["read"] and escaped["merged"] < benchstats.ENOUGH:
        short.append(f"merged PRs: {escaped['merged']} of {benchstats.ENOUGH}")
    data = {"repo": repo, "span": args.since, "since": start.isoformat(timespec="seconds"), "runs": len(runs),
            "need": benchstats.ENOUGH, "commands": commands, "steps": steps, "unreadable_steps": damaged,
            "review": review, "flow": flow, "escapes": escaped, "flags": flags, "not_enough": short}
    args.detail.update(runs=len(runs), flags=[flag["text"] for flag in flags])
    lines = [f"{repo}: {len(runs)} runs in the last {args.since}"]
    if commands:
        lines += ["", "commands"] + [_command(name, got) for name, got in commands.items()]
    if steps:
        lines += ["", "steps"] + [_step(name, got) for name, got in steps.items()]
    lines += ["", *_review_lines(review), "", *_flow_lines(flow), "", *_escape_lines(escaped)]
    lines += ["", "flags"] + ([f"  {flag['text']}" for flag in flags] or ["  none raised"])
    if short or not runs:
        lines.append("not enough data: " + ("; ".join(short) or f"0 of {benchstats.ENOUGH} runs"))
    if damaged:
        lines.append(f"{damaged} step record{'' if damaged == 1 else 's'} could not be read and "
                     f"{'is' if damaged == 1 else 'are'} left out of the step numbers")
    if len(read) >= READ:
        lines.append(f"only the newest {READ} runs were read")
    cli.emit(args, data, "\n".join(lines))
    return 0


def _command(name: str, got: dict) -> str:
    outcomes = "  ".join(f"{outcome} {count}" for outcome, count in got["outcomes"].items())
    return (f"  {name:<12}{got['runs']} runs  {outcomes}  median {got['median_seconds']:.1f}s  "
            f"p90 {got['p90_seconds']:.1f}s")


def _step(name: str, got: dict) -> str:
    cost = ("caught nothing" if got["seconds_per_failure"] is None
            else f"{got['seconds_per_failure']:.1f}s per failure caught")
    median = "-" if got["median_seconds"] is None else f"{got['median_seconds']:.1f}s"
    return (f"  {name:<24}ran {got['ran']}  failed {got['failed']}  blocked {got['blocked']}  "
            f"skipped {got['skipped']}  median {median}  {cost}")


def _review(repo: str, start, runs, threshold: float, points=()) -> dict:
    """The review section: what the reviews table and the review runs in the window say. A head passed by
    the same number review compared: with review.calibration, the probability of its raw score."""
    rows = [row for row in records.reviews(repo) if benchstats.when(row["created_at"]) >= start]
    review_runs = [run for run in runs if run["command"] == "review"]
    return {"threshold": threshold, **({"calibrated": True} if points else {}), **benchreview.prs(rows, threshold, points),
            "later_rounds": benchreview.later_rounds(rows, threshold, points),
            "reviewers": benchreview.reviewers(rows, review_runs), **benchreview.by_size(rows, review_runs),
            "findings": benchreview.findings(rows), "cost": benchreview.cost(rows, review_runs),
            "duplicates": benchreview.duplicates(rows)}


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}{'' if number == 1 else 's'}"


def _review_lines(review: dict) -> list[str]:
    if not review["prs"] and not review["reviewers"]:
        return ["review: none recorded in this window"]
    rounds, heads, later, cost = (review[key] for key in ("rounds_per_pr", "heads_to_pass", "later_rounds", "cost"))
    lines = [f"review (pass mark {review['threshold']:.2f}"
             + (", held against the probability review.calibration gives each raw score)" if review.get("calibrated")
                else ")")]
    if review["prs"]:
        lines.append(f"  {_count(review['prs'], 'PR')} reviewed; rounds per PR: median {rounds['median']:g}, "
                     f"most {rounds['max']}")
        took = f", median {heads['median']:g}, most {heads['max']}" if heads["passed"] else ""
        lines.append(f"  heads to pass: {_count(heads['passed'], 'PR')} passed{took}; {heads['not_passed']} not passed")
        lines.append(f"  later rounds: {later['rounds']} on {_count(later['heads'], 'head')}, {later['seconds']:.1f}s; "
                     f"raised a first blocking finding {_count(later['new_blocking'], 'time')}, changed the decision "
                     f"{_count(later['changed_decision'], 'time')}")
    for name, got in review["reviewers"].items():
        share = "" if got["timeout_rate"] is None else f" ({got['timeout_rate']:.0%})"
        median = "-" if got["median_seconds"] is None else f"{got['median_seconds']:.1f}s"
        lines.append(f"  {name}: answered {got['answered']}, timed out {got['timed_out']} of {_count(got['asked'], 'ask')}"
                     f"{share}, other errors {got['errors']}, median {median}")
    for band in review["sizes"]:
        size = "larger diffs" if band["up_to"] is None else f"up to {band['up_to']:,} bytes"
        lines.append(f"  {size}: {band['timed_out']} of {_count(band['asked'], 'ask')} timed out "
                     f"({_count(band['runs'], 'review run')})")
    unknown = review["unknown_size"]
    if unknown["runs"]:
        lines.append(f"  diff size not recorded: {unknown['timed_out']} of {_count(unknown['asked'], 'ask')} timed out "
                     f"({_count(unknown['runs'], 'review run')})")
    found = review["findings"]
    lines.append(f"  findings: {found['fixed']} fixed, {found['dismissed']} dismissed, {found['open']} open")
    missing = cost["runs_without_jev_cost"]
    lines.append(f"  cost: JEV ${cost['jev_cost']:.4f} in {_count(cost['jev_calls'], 'call')}"
                 + (f" ({_count(missing, 'review run')} recorded no JEV cost)" if missing else "")
                 + (f", ${cost['jev_cost_from_rows']:.4f} of it counted from review rows no run recorded a cost for"
                    if cost["jev_cost_from_rows"] else "")
                 + "; reviewers not measured (their CLIs report no cost)")
    return lines


def _flow(slug, repo: str, start, runs) -> dict:
    """The flow section: opened to staged, staged to promoted, and the scheduled runs."""
    landed = benchflow.first_seen(row for row in records.pr_actions(repo, "landed")
                                  if benchstats.when(row["created_at"]) >= start)
    opened, source = ({}, "not needed") if not landed else _opened(slug, repo, landed)
    return {**benchflow.flow(opened, landed, benchflow.promotions(runs)), "opened_from": source,
            "scheduled": benchflow.scheduled(runs)}


def _opened(slug, repo: str, landed: dict):
    """When each landed PR was opened, and where that came from: GitHub when it answers, else the
    ledger's first record of the PR, with the reason."""
    why = "the repo has no GitHub origin"
    if slug:
        try:
            listed = gh.pr_list(slug, state="all", fields="number,createdAt")
            return {pr["number"]: benchstats.when(pr["createdAt"]) for pr in listed if pr["number"] in landed}, "github"
        except (CmemError, KeyError, TypeError) as exc:
            why = str(exc)
    seen = benchflow.first_seen(records.reviews(repo) + records.pr_actions(repo))
    return {pr: at for pr, at in seen.items() if pr in landed}, f"ledger ({why})"


def _span(got: dict, noun: str) -> str:
    if not got["prs"]:
        return f"{noun}: no PR to measure"
    return f"{noun}: {_count(got['prs'], 'PR')}, median {got['median_hours']:.1f}h, p90 {got['p90_hours']:.1f}h"


def _flow_lines(flow: dict) -> list[str]:
    staged, promoted = flow["opened_to_staged"], flow["staged_to_promoted"]
    if flow["opened_from"] == "not needed" and not flow["scheduled"]:
        return ["flow: no PR landed and no scheduled run recorded in this window"]
    lines = ["flow"]
    if flow["opened_from"] != "not needed":
        source = ("PR opening times from GitHub" if flow["opened_from"] == "github" else
                  "PR opening times from the ledger's first record of each PR, because "
                  + flow["opened_from"][len("ledger ("):-1])
        lines.append(f"  {_span(staged, 'opened to staged')}"
                     + (f"; {flow['opened_unknown']} with no usable opening time" if flow["opened_unknown"] else ""))
        lines.append(f"    {source}")
        lines.append(f"  {_span(promoted, 'staged to promoted')}"
                     + (f"; {flow['not_promoted']} staged and not promoted" if flow["not_promoted"] else ""))
    for name, got in flow["scheduled"].items():
        unknown = got["trigger_unknown"]
        lines.append(f"  {name}: {_count(got['scheduled'], 'scheduled run')}, {got['nothing_to_do']} with nothing to do "
                     f"({got['share']:.0%})" + (f"; {_count(unknown, 'run')} with no trigger recorded" if unknown else ""))
    return lines


def _escapes(root, settings, start) -> dict:
    """The escapes section, read from the base branch as this checkout has it. Nothing is fetched."""
    base, days = settings["base"], settings["bench"]["escape_days"]
    ref = next((ref for ref in (f"origin/{base}", base) if gitio.ref_exists(root, ref)), None)
    if ref is None:
        return {"read": False, "heuristic": True, "why": f"no branch {base} in this checkout"}
    return {"read": True, "ref": ref, **benchescapes.escapes(benchescapes.read(root, ref, start), days)}


def _escape_lines(found: dict) -> list[str]:
    if not found["read"]:
        return [f"escapes: not read ({found['why']})"]
    lines = [f"escapes (a heuristic: it reads commit subjects and changed files on {found['ref']})"]
    if not found["merged"]:
        return lines + [f"  no merged PR on {found['ref']} in this window"]
    undone = sum(item["kind"] == "reverted" for item in found["escaped"])
    lines.append(f"  {len(found['escaped'])} of {_count(found['merged'], 'merged PR')} ({found['share']:.0%}): {undone} "
                 f"reverted, {len(found['escaped']) - undone} followed within {found['escape_days']} days by a fix to "
                 "the same code")
    lines += [f"  PR #{item['pr']} {item['kind']} {item['days']:.1f} days later by {item['by'][:8]} "
              f"\"{item['by_subject']}\" ({', '.join(item['files']) or 'no shared code file'})"
              for item in found["escaped"]]
    return lines
