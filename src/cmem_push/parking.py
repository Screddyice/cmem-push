"""A pull request that is out of tries is parked: it stops taking reviewers' time until a person acts.

    tried = heads(slug, number, sha)       heads reviewed since it was last parked, this one last
    why = due(cfg, result, tried)          "" or why it is parked now
    park(slug, result)                     the label `parked` and a `blocked` record with the reason
    release(slug, number)                  the label comes off: it is back in the queue

A pull request is parked when a head is not settled after review.max_rounds, when review.max_heads
heads were reviewed and none passed, or when no reviewer answered on one head in review.max_silent_runs
review runs in a row (silent_runs). The failure status and the one comment are the review's own:
section() is the part of that comment that says what is open and what was tried. Removing the label,
or pushing a new commit, puts the pull request back in the queue, and the count of heads starts again.
"""
import re

from . import calibration, gh, ledger, records

_OPEN = re.compile(r"\(open(?:: .*)?\)$", re.S)  # how history.listed ends the line of a finding that is still open
RUNS = 200  # review runs looked through, newest first, for silent_runs
LABEL = "parked"
PREFIX = "parked: "
ABOUT = "cmem-push: out of review tries. Remove this label or push a commit to put it back in the queue."


def heads(slug, number, sha) -> list[str]:
    """The heads of this pull request reviewed since it was last parked, oldest first, with sha last."""
    parked = [row for row in records.pr_actions(slug, "blocked")
              if row["pr"] == int(number) and str(row["note"]).startswith(PREFIX)]
    rows, cut = [row for row in records.reviews(slug, number) if not row["error"]], 0  # nobody answered: no review
    if parked:  # the ledger's clock ticks in seconds: in the parking's own second, only the parked head came before
        when, head = parked[-1]["created_at"], parked[-1]["sha"]
        cut = max((row["id"] for row in rows if row["created_at"] < when
                   or (row["created_at"] == when and row["sha"] == head)), default=0)
    found = dict.fromkeys(row["sha"] for row in rows if row["id"] > cut)
    found.pop(sha, None)
    return [*found, sha]


def silent_runs(slug, number, sha, this_run) -> int:
    """How many review runs in a row, this one last, asked reviewers about this head and got no answer
    from any. this_run is the ids of the review rows this run wrote. A run counts when it wrote rows on
    the head and every one holds an error (no answer). An earlier run that reviewed this pull request
    in any other way (an answer, a score JEV could not give, another head, nobody asked) ends the count,
    and so does the last parking: taking the label off starts it again. Runs about other pull requests
    are passed over. 0 when this run itself got an answer or asked nobody."""
    parked = [row for row in records.pr_actions(slug, "blocked")
              if row["pr"] == int(number) and str(row["note"]).startswith(PREFIX)]
    every = records.reviews(slug, number)
    cut = max((row["id"] for row in every if parked and row["created_at"] <= parked[-1]["created_at"]), default=0)
    rows = {row["id"]: row for row in every if row["sha"] == sha and row["id"] > cut}
    mine = [rows[ident] for ident in this_run if ident in rows]
    if not mine or any(not row["error"] for row in mine):
        return 0
    count = 1
    for run in ledger.recent_runs(RUNS, command="review", repo=slug):
        detail = run.get("detail") if isinstance(run.get("detail"), dict) else {}
        if parked and run["started_at"] <= parked[-1]["created_at"]:
            break
        listed = [ident for ident in detail.get("reviews") or [] if ident in rows]
        if listed and all(rows[ident]["error"] for ident in listed):
            count += 1
        elif listed or str(number) in (detail.get("diff_sizes") or {}):
            break
    return count


def due(cfg, result, tried) -> str:
    """Why this pull request is parked now, or "" when it is not."""
    if result.outcome == "pass":
        return ""
    if result.outcome == "unsure":
        return result.reason
    limit = cfg.review.max_heads
    if len(tried) >= limit:
        return f"{len(tried)} heads of this pull request were reviewed and none passed (review.max_heads is {limit})"
    return ""


def labelled(pr) -> bool:
    return any((label or {}).get("name") == LABEL for label in pr.get("labels") or [])


def was(description) -> bool:
    """Does this status description say the head was parked?"""
    return str(description or "").startswith(PREFIX)


def park(slug, result) -> None:
    gh.run(["label", "create", LABEL, "--repo", slug, "--force", "--description", ABOUT])  # --force: fine if it exists
    gh.run(["pr", "edit", str(result.number), "--repo", slug, "--add-label", LABEL])
    records.add_pr_action(slug, result.number, result.sha, "blocked", verdict="parked", note=PREFIX + result.parked)


def release(slug, number) -> None:
    gh.run(["pr", "edit", str(number), "--repo", slug, "--remove-label", LABEL])


def section(result) -> list[str]:
    """The lines of the comment that say why it is parked, what is open and what was tried."""
    items = result.items
    still = [f"- {item.label()} (finding {item.id}"
             + (", confirmed by a failing test" if item.state == "confirmed" else "") + ")"
             for item in items if item.blocks]
    still += [f"- {line}" for line in result.earlier if "[blocking]" in line and _OPEN.search(line)]
    names = list(dict.fromkeys(name for current in result.rounds for name in current.reviewers))
    scores = [current.score for current in result.rounds if current.score is not None]
    count = {state: sum(item.state == state for item in items) for state in ("confirmed", "disputed", "unproven")}
    rounds = len(result.rounds)
    if not rounds and not result.repeat_of:
        still = still or ["- No reviewer gave an answer on this head, so nothing was found or scored."]
    tried = [f"- Heads reviewed: {', '.join(head[:7] for head in result.heads)}.",
             f"- This head: {rounds} round{'' if rounds == 1 else 's'} ({', '.join(names)})"
             + (f", lowest score {calibration.told(result.marks, min(scores))}" if scores else "")
             + f". Proofs: {count['confirmed']} confirmed, {count['disputed']} disputed, {count['unproven']} not made."]
    if not rounds:
        tried[1] = "- This head: no reviewer answered. " + " ".join(result.notes[-1:])
    if result.repeat_of:
        tried = [f"- Nobody was asked again: this same change was reviewed on head {result.repeat_of[:7]}."]
    return ["", "### Parked", "",
            f"{result.parked[:1].upper()}{result.parked[1:]}. This pull request is out of the review queue: remove the "
            f"label `{LABEL}` or push a new commit to put it back.", "", "Still open:", "",
            *(still or ["- No blocking finding is open: the merge score did not reach the threshold."]), "",
            "What was tried:", "", *tried]
