"""What this machine's own review runs said about a pull request, so that nobody is asked twice.

    keep(args, result)                     one entry per pull request in the run row ("pulls")
    last(slug, number, diff_hash)          the newest verdict on this same change, or None
    piece_passes(slug, number)             the pieces reviewed before, with their newest scores
    keep_combined(args, passes)            the pieces a combined review (preflight --review) scored
    combined_passes(repo)                  the pieces earlier combined reviews of this repo scored
    combined_known(repo)                   the known findings the last one left (known.py)

A pull request's pieces are kept in review runs and a combined review's in preflight runs, so neither is
ever read as the other's.

An entry is kept the moment the verdict is known, before anything is posted, so a run that could not
post (GitHub down, a token that may not set a status) does not send the same head to a reviewer again.
Only this tool writes these rows. A machine without them, a fresh CI runner, remembers nothing.
"""
from . import calibration, ledger

# The most runs of one repo looked through, newest first: over a year of hourly ones, read in under half a second.
# A blocked verdict that falls out of reach would give the same change a fresh chance to pass.
RUNS = 10_000


def keep(args, result) -> dict:
    """Put what is kept of result in the run row. The entry comes back so "posted" can be set later."""
    entry = {"repo": args.slug, "pr": result.number, "sha": result.sha, "outcome": result.outcome,
             "score": result.score, **calibration.extra(result.marks, result.score), "reason": result.reason,
             "diff_hash": result.diff_hash,
             "blocking": any(item.blocks for item in result.items), "parked": result.parked, "posted": False,
             "already": result.already, "split": result.split, "carried_from": result.carried_from,
             "repeat_of": result.repeat_of, "reviewed": bool(result.rounds or result.again), "pieces": result.piece_passes, "records": result.records}
    if result.again:  # the same verdict, told again: what it says is what it said
        entry.update({key: result.again[key] for key in ("blocking", "records")})  # no piece was looked at again
        entry["posted"] = result.again["posted"] and result.again["sha"] == result.sha
    elif not result.rounds:  # no model gave it, so it is worked out on every run, but its report is posted once
        entry["posted"] = any(pull.get("posted") for pull in _pulls(args.slug, result.number)
                              if (pull.get("sha"), pull.get("reason")) == (result.sha, result.reason))
    args.detail.setdefault("pulls", []).append(entry)
    return entry


def _pulls(slug, number):
    for row in ledger.recent_runs(RUNS, command="review", repo=slug):  # other repos' runs must not fill it
        for pull in reversed((row.get("detail") or {}).get("pulls") or []):
            if pull.get("repo") == slug and pull.get("pr") == number:
                yield pull


def last(slug, number, diff_hash) -> dict | None:
    """The newest verdict a review here gave this same change. A pass that was carried, a head that had its
    status already, a pull request that was split, and a diff that was refused before any model was asked
    (a secret, a forbidden path) are not reviews, so they are passed over."""
    return next((pull for pull in _pulls(slug, number) if pull.get("diff_hash") == diff_hash and pull.get("reviewed")),
                None)


def piece_passes(slug, number) -> dict:
    """Piece digest -> its newest score in an earlier run here for this pull request, 0 when it did not pass."""
    found = {}
    for pull in _pulls(slug, number):  # the newest score for a piece wins
        for digest, score in (pull.get("pieces") or {}).items():
            found.setdefault(digest, score)
    return found


def keep_combined(args, passes: dict, known) -> None:
    """Put a combined review's piece scores (digest -> score, 0 for one that did not pass) in its run row, and
    every known finding a release of this commit would go out with.
    Called only once a review has a verdict: a run blocked before that, or a diff no model was sent, keeps none. One
    blocked after it (an issue that could not be filed) keeps both, and the next run files what is missing."""
    args.detail["piece_passes"] = dict(passes)
    args.detail["known_findings"] = list(known)


def combined_passes(repo) -> dict:
    """Piece digest -> its newest score in an earlier combined review of this repo, 0 when it did not pass."""
    found = {}
    for row in ledger.recent_runs(RUNS, command="preflight", repo=repo):
        for digest, score in ((row.get("detail") or {}).get("piece_passes") or {}).items():
            found.setdefault(digest, score)
    return found


def combined_known(repo) -> list:
    """The known findings the newest combined review of this repo that had a verdict left."""
    rows = ledger.recent_runs(RUNS, command="preflight", repo=repo)
    kept = ((row.get("detail") or {}).get("known_findings") for row in rows)
    return next((found for found in kept if found is not None), [])
