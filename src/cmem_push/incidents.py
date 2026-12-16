"""Incidents: a landing that cost a contributor the credit. One is open while it is the newest
pr_actions row of its PR. Nobody clears one by hand: each real stage run looks again, and when the
cause is gone it writes a landed row, which closes it."""
from . import gh, gitio, landing, records


def note(base: str, commit: str, reason: str) -> str:
    return f"landed on {base} as {commit}, but {reason}"


def comment(base: str, commit: str, reason: str) -> str:
    return (f"Landed on `{base}` as {commit[:8]} by `cmem-push stage`, but {reason}. That is recorded as an "
            "incident. `stage` lands nothing more and `promote` moves nothing to users while it is open. "
            "The next `stage` run looks again and closes it by itself once the credit is right.")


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
