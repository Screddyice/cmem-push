"""A pass belongs to the diff it was given for.

    old = carrying.find(slug, cfg, run, number, sha, diff_hash)    # the earlier head whose pass moves to sha

When a pull request gets a new head that adds and removes the same lines in the same files as one that
passed before (a rebase, a restack after a part below it changed), the pass is carried instead of asking
every reviewer again. The hash of the reviewed change (changes.py) is in the status description. A pass is carried only from a status whose
creator `stage` would trust: an admin of the repo, or a login in review.trusted_reviewers. Anyone with
write access can post a status, so the creator is checked, not just the hash.
"""
from . import gh, records, verdicts

HEADS = 10  # earlier heads looked at, newest first
_QUERY = """query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) { pullRequest(number: $number) {
    timelineItems(last: 50, itemTypes: [HEAD_REF_FORCE_PUSHED_EVENT]) {
      nodes { ... on HeadRefForcePushedEvent { beforeCommit { oid } } } } } } }"""


def earlier_heads(slug, number, sha, run) -> list[str]:
    """Heads this pull request had before sha, newest first: what a force push replaced, then what the
    ledger holds reviews for. GitHub not answering leaves the ledger's, and the run says so."""
    owner, _, name = str(slug).partition("/")
    pushed = []
    try:
        found = gh.api("graphql", "POST", {"query": _QUERY, "owner": owner, "name": name, "number": int(number)})
        nodes = found["data"]["repository"]["pullRequest"]["timelineItems"]["nodes"]
        pushed = [node["beforeCommit"]["oid"] for node in nodes if node and node.get("beforeCommit")]
    except (gh.GhError, KeyError, TypeError, AttributeError):
        run.notes.append("could not read the pull request's force pushes from GitHub, so only heads in the ledger "
                         "were checked for a pass to carry")
    reviewed = [row["sha"] for row in records.reviews(slug, number)]
    heads = dict.fromkeys(head for head in [*reversed(pushed), *reversed(reviewed)] if head != sha)
    return list(heads)[:HEADS]


def find(slug, cfg, run, number, sha, diff_hash) -> str | None:
    """The earlier head whose trusted pass was given for this same diff, or None."""
    for old in earlier_heads(slug, number, sha, run):
        try:
            statuses = gh.statuses(slug, old)
        except gh.GhError:
            continue  # GitHub no longer has that commit
        last = next((s for s in statuses if s["context"] == verdicts.CONTEXT), None)  # newest first
        if not last or last["state"] != "success" or verdicts.read_hash(last["description"]) != diff_hash:
            continue
        if _trusted(slug, cfg, last["creator"]):
            return old
        run.notes.append(f"a pass on {old[:12]} with the same diff was not carried: its status was set by "
                         f"{last['creator'] or 'an unknown account'}, who is neither an admin nor in "
                         "review.trusted_reviewers")
    return None


def _trusted(slug, cfg, creator) -> bool:
    if not creator:
        return False
    if creator in list(cfg.review.trusted_reviewers):
        return True
    try:
        return gh.permission(slug, creator) == "admin"
    except gh.GhError:
        return False  # a permission that cannot be read is not trust
