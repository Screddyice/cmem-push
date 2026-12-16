"""A verdict belongs to the change it was given for.

    carrying.find(slug, cfg, run, number, sha, diff_hash, labelled, near)    # (earlier head, "pass" or "fail"), or None

When a pull request gets a new head that adds and removes the same lines in the same files as one that
passed before (a rebase, a restack after a part below it changed), the pass is carried instead of asking
every reviewer again. The hash of the reviewed change (changes.py) is in the status description. A new head
that repeats a change with an open blocking finding fails the same way, with nobody asked. Both are taken
only from a status whose creator `stage` would trust: an admin of the repo, or a login in
review.trusted_reviewers. Anyone with write access can post a status, so the creator is checked, not
just the hash.

A verdict that is missed costs more than a review: a blocked change would get a fresh chance to pass. So a
head is left out only past HEADS, which the run says, and a status that cannot be read stops the review.
"""
from . import gh, parking, records, staging, verdicts

# The most commits below this head, and the most force pushes (GitHub lists 100 at a time), that are looked
# at. Each is one read from GitHub, about 0.3 seconds. Heads in the ledger were reviewed here: all are read.
HEADS = 100
_QUERY = """query($owner: String!, $name: String!, $number: Int!, $heads: Int!) {
  repository(owner: $owner, name: $name) { pullRequest(number: $number) {
    timelineItems(last: $heads, itemTypes: [HEAD_REF_FORCE_PUSHED_EVENT]) {
      pageInfo { hasPreviousPage } nodes { ... on HeadRefForcePushedEvent { beforeCommit { oid } } } } } } }"""


def earlier_heads(slug, number, sha, run) -> list[str]:
    """Heads this pull request had before sha, newest first: what a force push replaced, then what the
    ledger holds reviews for. GitHub not answering leaves the ledger's, and the run says so."""
    owner, _, name = str(slug).partition("/")
    pushed = []
    try:
        found = gh.api("graphql", "POST", {"query": _QUERY, "owner": owner, "name": name, "number": int(number),
                                           "heads": HEADS})
        items = found["data"]["repository"]["pullRequest"]["timelineItems"]
        pushed = [node["beforeCommit"]["oid"] for node in items["nodes"] if node and node.get("beforeCommit")]
        if (items.get("pageInfo") or {}).get("hasPreviousPage"):
            run.notes.append(f"only the newest {HEADS} force pushes of this pull request were checked for an earlier "
                             "verdict, not the ones before those")
    except (gh.GhError, KeyError, TypeError, AttributeError):
        run.notes.append("could not read the pull request's force pushes from GitHub, so only the commits below this "
                         "head and heads in the ledger were checked for an earlier verdict")
    reviewed = [row["sha"] for row in records.reviews(slug, number) if not row["error"]]
    return list(dict.fromkeys(head for head in [*reversed(pushed), *reversed(reviewed)] if head != sha))


def find(slug, cfg, run, number, sha, diff_hash, labelled=False, near=()) -> tuple | None:
    """The newest trusted verdict another head got for this same change: (that head, "pass" or "fail"). None
    when there is none, when that review ended with neither a pass nor a blocking finding, and when a
    person took the label `parked` off since: then it is reviewed. near is the commits right below sha,
    newest first and at most HEADS of them: the heads before an ordinary push, which GitHub lists nowhere."""
    trust = staging.Trust(slug, cfg.review.trusted_reviewers)  # asks GitHub about an account once
    if len(near) >= HEADS:
        run.notes.append(f"only the {HEADS} commits right below this head were checked for an earlier verdict, not any "
                         "below those")
    newest = None  # (head, status) of the trusted verdict set last; heads in the order looked at break a tie
    for old in dict.fromkeys([*near, *earlier_heads(slug, number, sha, run)]):
        try:
            statuses = gh.statuses(slug, old)
        except gh.GhError as refused:
            if "HTTP 404" in refused.stderr or "HTTP 422" in refused.stderr:
                continue  # GitHub no longer has that commit
            raise  # it may hold a blocking finding: not read is not the same as no verdict
        last = next((s for s in statuses if s["context"] == verdicts.CONTEXT), None)  # newest first
        if not last or verdicts.read_hash(last["description"]) != diff_hash:
            continue
        if trust(last["creator"]):
            if newest is None or (last.get("created_at") or "") > (newest[1].get("created_at") or ""):
                newest = old, last
            continue
        if last["state"] == "success":
            run.notes.append(f"a pass on {old[:12]} with the same diff was not carried: its status was set by "
                             f"{last['creator'] or 'an unknown account'}, who is neither an admin nor in "
                             "review.trusted_reviewers")
    if newest is None:
        return None
    old, last = newest
    if last["state"] == "success":
        return old, "pass"
    lifted = parking.was(last["description"]) and not labelled
    return (old, "fail") if verdicts.blocked(last) and not lifted else None
