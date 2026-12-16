"""Incidents: a landing that cost a contributor the credit, or one that could not be read back to
see. One is open while it is the newest
pr_actions row of its PR. Each real stage run looks again, and when the cause is gone it writes a
landed row, which closes it. When the cause will not go away, an admin closes it with
`stage --close-incident N --why "..."`."""
import re

from . import gh, gitio, landing, records

_ON_STATUS = re.compile(r"incident on #(\d+): ")


def note(base: str, commit: str, reason: str) -> str:
    return f"landed on {base}" + (f" as {commit}" if commit else "") + f", but {reason}"


def comment(base: str, commit: str, reason: str) -> str:
    return (f"Landed on `{base}` as {commit[:8]} by `cmem-push stage`, but {reason}. That is recorded as an "
            "incident. `stage` lands nothing more and `promote` moves nothing to users while it is open. "
            "The next `stage` run looks again and closes it by itself once the credit is right.")


def on_status(number: int, reason: str) -> str:
    """The cmem-push/staging description an incident leaves on the base tip."""
    return f"incident on #{number}: {reason}"


def adopt(slug, seen: dict, tip: str) -> None:
    """Take up an incident this machine's ledger never saw. seen is the trusted cmem-push/staging
    status on the base tip: the run that hit the incident left it there, so a CI runner that starts
    with an empty ledger holds the queue too. One this ledger already closed is not taken up again."""
    found = _ON_STATUS.match(seen["description"] or "") if seen["state"] == "failure" else None
    if not found:
        return
    last = records.last_pr_action(slug, int(found[1]))
    if last and (last["action"] == "incident" or last["note"].startswith("incident closed")):
        return
    records.add_pr_action(slug, int(found[1]), "", "incident", note=f"from the status on {tip[:8]}: {seen['description']}")


def listed(slug) -> list[dict]:
    """The open incidents as the ledger has them. Nothing is asked of GitHub."""
    return [{"number": row["pr"], "commit": None, "reason": row["note"]} for row in records.open_incidents(slug)]


def recheck(repo, slug, cfg) -> tuple[list[dict], list[dict]]:
    """Look at every open incident again. Returns (still open, closed now). One is closed when its
    commit is no longer on the base or the credit check passes."""
    still, closed = [], []
    rows = records.open_incidents(slug)
    if rows:
        gitio.fetch(repo, "origin", f"+refs/heads/{cfg.base}:refs/remotes/origin/{cfg.base}")
    for row in rows:
        pr = gh.pr_view(slug, row["pr"], "state,mergeCommit,author,headRefOid")
        with gh._shape("the pull request of an incident"):
            commit = (pr["mergeCommit"] or {}).get("oid") if pr["state"] == "MERGED" else None
            facts = {"number": row["pr"], "author": pr["author"]["login"], "sha": row["sha"] or pr["headRefOid"]}
        if not commit:  # not one of ours to judge: it stays open with what was written down
            still.append({"number": row["pr"], "commit": None, "reason": row["note"]})
            continue
        if not gitio.ref_exists(repo, commit) or not gitio.is_ancestor(repo, commit, f"origin/{cfg.base}"):
            reason, why = "", f"{commit[:8]} is no longer on {cfg.base}"
        else:
            reason, why = landing.credit(repo, slug, facts, cfg.merge.method, commit), "the credit is right now"
        if reason:
            still.append({"number": row["pr"], "commit": commit, "reason": reason})
        else:
            records.add_pr_action(slug, row["pr"], row["sha"], "landed", note=f"incident closed: {why}")
            closed.append({"number": row["pr"], "why": why})
    return still, closed
