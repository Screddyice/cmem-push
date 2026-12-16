"""What this machine's own review runs said about a pull request, so that nobody is asked twice.

    keep(args, result)                     one entry per pull request in the run row ("pulls")
    last(slug, number, diff_hash)          the newest verdict on this same change, or None
    piece_passes(slug, number)             the pieces that passed before, with their scores

An entry is kept the moment the verdict is known, before anything is posted, so a run that could not
post (GitHub down, a token that may not set a status) does not send the same head to a reviewer again.
Only this tool writes these rows. A machine without them, a fresh CI runner, remembers nothing.
"""
from . import ledger

RUNS = 200  # review runs looked through, newest first


def keep(args, result) -> dict:
    """Put what is kept of result in the run row. The entry comes back so "posted" can be set later."""
    entry = {"repo": args.slug, "pr": result.number, "sha": result.sha, "outcome": result.outcome,
             "score": result.score, "reason": result.reason, "diff_hash": result.diff_hash,
             "blocking": any(item.blocks for item in result.items), "parked": result.parked, "posted": False,
             "already": result.already, "split": result.split, "carried_from": result.carried_from,
             "repeat_of": result.repeat_of, "pieces": result.piece_passes, "records": result.records}
    if result.again:  # the same verdict, told again: what it says is what it said
        entry.update({key: result.again[key] for key in ("blocking", "pieces", "records")})
        entry["posted"] = result.again["posted"] and result.again["sha"] == result.sha
    args.detail.setdefault("pulls", []).append(entry)
    return entry


def _pulls(slug, number):
    for row in ledger.recent_runs(RUNS, command="review"):
        for pull in reversed((row.get("detail") or {}).get("pulls") or []):
            if pull.get("repo") == slug and pull.get("pr") == number:
                yield pull


def last(slug, number, diff_hash) -> dict | None:
    """The newest verdict a review here gave this same change. A pass that was carried, a head that had
    its status already and a pull request that was split are not reviews, so they are passed over."""
    return next((pull for pull in _pulls(slug, number) if pull.get("diff_hash") == diff_hash and "blocking" in pull
                 and not (pull["already"] or pull["split"] or pull["carried_from"])), None)


def piece_passes(slug, number) -> dict:
    """Piece digest -> score for the pieces of this pull request that passed in an earlier run here."""
    found = {}
    for pull in _pulls(slug, number):  # the newest score for a piece wins
        for digest, score in (pull.get("pieces") or {}).items():
            found.setdefault(digest, score)
    return found
