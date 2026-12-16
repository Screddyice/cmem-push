"""What stage reads about an open pull request, and the reasons it may not land yet."""
import os
import re
import time

from . import gh, opening, records, workflows

REVIEW, STAGING, PREFLIGHT, INTEGRATION, SIZE = (f"cmem-push/{name}" for name in ("review", "staging", "preflight",
                                                                                 "integration", "size"))
CI_CONTEXTS = (STAGING, PREFLIGHT, SIZE)  # what CI sets; stage.ci_account is trusted for these and nothing else
HOLD, PARKED = "hold", "parked"
_PARKED_NOTE = "parked: "  # review puts this in front of the reason, in its ledger note and in its status
PR_FIELDS = ("number,title,url,isDraft,author,baseRefName,headRefName,headRefOid,mergeable,labels,isCrossRepository,"
             "body")
OWN_FIELDS = "isDraft,headRefName,isCrossRepository,body"  # what split_draft reads
STAYS_DRAFT = "stays a draft: stage marks it ready for review only when nothing else holds it"
_PART = re.compile(r".-part-([1-9][0-9]*)$")  # how `pr --split` names a part's branch: <branch>-part-<k>
GREEN = ("success", "neutral", "skipped")  # check-run conclusions that are not a failure
ASKS, WAIT = 3, 3.0  # how often an unknown "mergeable" is asked again, and the seconds between two asks


def split_draft(pr) -> bool:
    """Whether this pull request (gh's fields, OWN_FIELDS at least) is a draft only because `pr --split`
    opened it as a later part of a stack, so stage may mark it ready once it is otherwise ready.

    `pr --split` names a part's branch <branch>-part-<k>, opens it from this repo with its own
    description block, and makes every part after the first a draft. A fork's branch is never one of
    ours, a part 1 is a draft only when a person asked for one, and a draft a person opened has no
    description block of ours: all of those stay drafts."""
    part = _PART.search(pr.get("headRefName") or "")
    return bool(pr.get("isDraft") and not pr.get("isCrossRepository") and part and int(part[1]) >= 2
                and opening.START in (pr.get("body") or ""))


def owned(pr) -> bool:
    """Whether this pull request (OWN_FIELDS at least) is on a branch this tool may finish on its own: a
    branch of this repo that is not a draft a person is still working on. A later part of our own split
    is a draft and still counts. `resolve --all --own` and the hourly run both choose with this."""
    return not pr.get("isCrossRepository") and (not pr.get("isDraft") or split_draft(pr))


def scheduled() -> bool:
    """Whether the repo's schedule started this run. GitHub says so; anything else was started by someone."""
    return os.environ.get("GITHUB_EVENT_NAME") == "schedule"


class Trust:
    """Whether a status of this context set by this account counts: an admin on the repo, or a login listed
    in review.trusted_reviewers. Anyone with write access can post a status, so the name alone proves nothing.
    Calling it gives True, False, or None when GitHub would not say (it refuses the question to an
    account without push access, which is who runs a dry run on someone else's repo).

    ci_account (stage.ci_account) is the account CI runs as. Its statuses count for CI_CONTEXTS and never
    for any other context, whatever else is true of it: a workflow anyone with write access can run must
    not be able to pass a review. "" trusts nobody extra. login is the creator GitHub reports."""

    def __init__(self, slug, listed=(), ci_account=""):
        self.slug, self.known = slug, {str(login).lower(): True for login in listed}
        self.ci = str(ci_account or "").strip().lower()

    def __call__(self, login, context=None):
        key = str(login or "").strip().lower()
        if not key:
            return False
        if self.ci and key == self.ci:
            return context in CI_CONTEXTS
        if key not in self.known:
            try:
                self.known[key] = gh.permission(self.slug, login) == "admin"
            except gh.GhError as refused:
                if "HTTP 404" in refused.stderr:  # not a collaborator at all, a bot for one
                    self.known[key] = False
                elif "HTTP 403" in refused.stderr:
                    self.known[key] = None
                else:
                    raise
        return self.known[key]


def checks(runs, statuses) -> dict:
    """Check runs and commit statuses on one commit as names under green, failing, running and waiting.

    Some CI reports with a commit status, so one counts as a check; this tool's own cmem-push/ statuses
    do not. Statuses come newest first, and the newest of a context is the one that counts. Waiting
    means a person has to approve the run on GitHub; stage lists those and never approves one.
    """
    found, seen = {"green": [], "failing": [], "running": [], "waiting": []}, set()
    for run in runs:
        if run["conclusion"] == "action_required" or run["status"] == "waiting":
            kind = "waiting"
        elif run["status"] != "completed":
            kind = "running"
        else:
            kind = "green" if run["conclusion"] in GREEN else "failing"
        found[kind].append(run["name"])
    for status in statuses:
        context = status["context"]
        if context in seen or context.startswith("cmem-push/"):
            continue
        seen.add(context)
        found[{"success": "green", "pending": "running"}.get(status["state"], "failing")].append(context)
    return found


def verdict(statuses, context, trust) -> dict:
    """The newest status of this context that a trusted account set. state is None when there is none.
    ignored lists accounts whose status did not count, unchecked those GitHub would not answer about."""
    found = {"state": None, "creator": "", "description": "", "ignored": [], "unchecked": []}
    for status in statuses:
        if status["context"] != context:
            continue
        trusted = trust(status["creator"], context)
        if trusted:
            return {**found, "state": status["state"], "creator": status["creator"],
                    "description": status["description"]}
        skipped = found["unchecked" if trusted is None else "ignored"]
        if status["creator"] not in skipped:
            skipped.append(status["creator"])
    return found


def pr_of(slug, sha: str) -> int | None:
    """The merged pull request this commit came from, or None. GitHub also lists open pull requests whose
    branch happens to hold the commit; those did not bring it."""
    found = gh.api(f"repos/{gh._repo(slug)}/commits/{gh._seg(sha, 'the commit')}/pulls")
    with gh._shape("the pull requests of a commit"):
        merged = [pr for pr in found if pr["merged_at"]]
        exact = [pr for pr in merged if pr.get("merge_commit_sha") == sha]
        return (exact or merged)[0]["number"] if merged else None


def look(slug, pr, trust, sleep=time.sleep) -> dict:
    """One open PR (an entry of gh.pr_list with PR_FIELDS) with what stage needs to decide about it.
    A draft is not asked about any further, checks and review staying None, unless it is ours."""
    with gh._shape("an open pull request"):
        facts = {"number": pr["number"], "title": pr["title"], "url": pr.get("url") or "",
                 "author": (pr.get("author") or {}).get("login") or "", "draft": bool(pr["isDraft"]),
                 "labels": [label["name"] for label in pr["labels"]], "base": pr["baseRefName"],
                 "head": pr["headRefName"], "sha": pr["headRefOid"], "fork": bool(pr.get("isCrossRepository")),
                 "mergeable": pr["mergeable"], "checks": None, "review": None,
                 "preflight": None, "ours": split_draft(pr)}
    if facts["draft"] and not facts["ours"]:
        return facts
    statuses = gh.statuses(slug, facts["sha"])
    facts["review"], facts["preflight"] = verdict(statuses, REVIEW, trust), verdict(statuses, PREFLIGHT, trust)
    facts["checks"] = checks(workflows.checks_of_code(slug, facts["sha"]), statuses)
    for _ in range(ASKS):  # GitHub works this out in the background and says UNKNOWN until it has
        if facts["mergeable"] != "UNKNOWN":
            break
        sleep(WAIT)
        facts["mergeable"] = gh.pr_mergeable(slug, facts["number"])
    return facts


def parked_why(repo, number) -> str:
    """What the ledger says about why this PR was parked: the note of its last record when that is a
    blocked one. Empty when this machine's ledger does not know."""
    last = records.last_pr_action(repo, number)
    return last["note"].removeprefix(_PARKED_NOTE) if last and last["action"] == "blocked" else ""


def parked(slug) -> tuple[list[dict], str]:
    """The parked pull requests, each with number, title, why and since, and a warning or "".

    GitHub's label decides: a person takes it off to put a pull request back in the queue. The reason is
    in this machine's ledger, or in the review status another machine set. When GitHub cannot be read
    the ledger's own list is given, with a warning that says that is what it is."""
    remembered = {}
    for row in records.pr_actions(slug):
        remembered[row["pr"]] = row
    remembered = {number: row for number, row in remembered.items()
                  if row["action"] == "blocked" and row["note"].startswith(_PARKED_NOTE)}

    def entry(number, title="", why="") -> dict:
        row = remembered.get(number)
        return {"number": number, "title": title, "why": row["note"].removeprefix(_PARKED_NOTE) if row else why,
                "since": row["created_at"] if row else ""}

    found = []
    try:
        listed = gh.pr_list(slug, fields="number,title,labels,headRefOid")
        with gh._shape("the open pull requests"):
            for pr in listed:
                if PARKED not in {label["name"].lower() for label in pr["labels"]}:
                    continue
                said = "" if pr["number"] in remembered else next(
                    (status["description"] for status in gh.statuses(slug, pr["headRefOid"])
                     if status["context"] == REVIEW), "")
                found.append(entry(pr["number"], pr["title"],
                                   said.removeprefix(_PARKED_NOTE) if said.startswith(_PARKED_NOTE) else ""))
    except gh.GhError as failed:
        return [entry(number) for number in sorted(remembered)], (
            f"GitHub could not be read, so the parked list is what this machine's ledger remembers: {failed}")
    return sorted(found, key=lambda pr: pr["number"]), ""


def _status_reasons(found: dict, context: str, sha: str) -> list[str]:
    if found["state"] == "success":
        return []
    if found["state"]:
        return [f"{context} is {found['state']} on {sha}" + (f" ({found['description']})" if found["description"] else "")]
    reasons = [f"the {context} status is from {who}, who is neither an admin nor a trusted reviewer"
               for who in found["ignored"]]
    reasons += [f"cannot tell whether {who} may set {context}: GitHub refused the permission question"
                for who in found["unchecked"]]
    return reasons or [f"no {context} status on {sha}"]


def why_not(facts: dict, base: str) -> list[str]:
    """Every reason this PR cannot land on base now, in plain words. An empty list means it is ready.
    A draft of ours with no other reason is ready: stage marks it ready for review just before it lands."""
    if facts["draft"] and not facts.get("ours"):
        return ["is a draft"]
    labels, sha, reasons = {label.lower() for label in facts["labels"]}, facts["sha"][:8], []
    if HOLD in labels:
        reasons.append("has the hold label")
    if PARKED in labels:
        reasons.append("is parked" + (f": {facts['parked']}" if facts.get("parked") else ""))
    if facts["base"] != base:
        reasons.append(f"targets {facts['base']}, not {base}")
    if facts["mergeable"] == "CONFLICTING":
        reasons.append(f"conflicts with {base}: left for resolve")
    elif facts["mergeable"] != "MERGEABLE":
        reasons.append(f"GitHub has not said whether it can be merged (asked {ASKS} more times)")
    reasons += check_reasons(facts["checks"], sha) + _status_reasons(facts["review"], REVIEW, sha)
    return reasons + [STAYS_DRAFT] if facts["draft"] and reasons else reasons


def check_reasons(found: dict, sha: str) -> list[str]:
    """Why the checks on a commit are not all green: none at all, failing, still running, or waiting."""
    reasons = [] if any(found.values()) else [f"has no checks on {sha}"]
    for kind, said in (("failing", "checks failing"), ("running", "checks still running"),
                       ("waiting", "checks waiting for a maintainer's approval")):
        if found[kind]:
            reasons.append(f"{said}: {', '.join(found[kind])}")
    return reasons
