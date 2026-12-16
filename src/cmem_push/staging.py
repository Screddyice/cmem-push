"""What stage reads about an open pull request. Whether it may land is decided in decision.py."""
import os
import re
import time

from . import decision, gh, opening, records, workflows

REVIEW, STAGING, PREFLIGHT, INTEGRATION, SIZE = (f"cmem-push/{name}" for name in ("review", "staging", "preflight",
                                                                                 "integration", "size"))
CI_CONTEXTS = (STAGING, PREFLIGHT, SIZE)  # what CI sets; stage.ci_account is trusted for these and nothing else
PARKED = "parked"
_PARKED_NOTE = "parked: "  # review puts this in front of the reason, in its ledger note and in its status
PR_FIELDS = ("number,title,url,isDraft,author,baseRefName,headRefName,headRefOid,mergeable,labels,isCrossRepository,"
             "body")
OWN_FIELDS = "isDraft,headRefName,isCrossRepository,body"  # what split_draft reads
_PART = re.compile(r".-part-([1-9][0-9]*)$")  # how `pr --split` names a part's branch: <branch>-part-<k>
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


def pr_of(slug, sha: str) -> int | None:
    """The merged pull request this commit came from, or None. GitHub also lists open pull requests whose
    branch happens to hold the commit; those did not bring it."""
    found = gh.api(f"repos/{gh._repo(slug)}/commits/{gh._seg(sha, 'the commit')}/pulls")
    with gh._shape("the pull requests of a commit"):
        merged = [pr for pr in found if pr["merged_at"]]
        exact = [pr for pr in merged if pr.get("merge_commit_sha") == sha]
        return (exact or merged)[0]["number"] if merged else None


def look(slug, pr, trust, sleep=time.sleep) -> dict:
    """One open PR (an entry of gh.pr_list with PR_FIELDS) with the facts judge() decides on. A draft is
    not asked about any further, its runs and statuses staying None, unless it is ours."""
    with gh._shape("an open pull request"):
        facts = {"number": pr["number"], "title": pr["title"], "url": pr.get("url") or "",
                 "author": (pr.get("author") or {}).get("login") or "", "draft": bool(pr["isDraft"]),
                 "labels": [label["name"] for label in pr["labels"]], "base": pr["baseRefName"],
                 "head": pr["headRefName"], "sha": pr["headRefOid"], "fork": bool(pr.get("isCrossRepository")),
                 "mergeable": pr["mergeable"], "runs": None, "statuses": None,
                 "ours": split_draft(pr)}
    if facts["draft"] and not facts["ours"]:
        return facts
    facts["statuses"] = decision.settled(gh.statuses(slug, facts["sha"]), trust, REVIEW, PREFLIGHT)
    facts["runs"] = workflows.checks_of_code(slug, facts["sha"])
    for _ in range(ASKS):  # GitHub works this out in the background and says UNKNOWN until it has
        if facts["mergeable"] != "UNKNOWN":
            break
        sleep(WAIT)
        facts["mergeable"] = gh.pr_mergeable(slug, facts["number"])
    return facts


def judge(asked: list[tuple[dict, str]]) -> list[list[str]]:
    """For each (facts, the branch it should land on): every reason it cannot land there now, and none when it
    is ready. It also writes what was found into the facts as "checks", "review" and "preflight" (see
    decision.py). One call for every pull request of a run: each call starts Node once."""
    answers = decision.ask([decision.about_pull(facts, onto, ASKS) for facts, onto in asked])
    for (facts, _), found in zip(asked, answers):
        facts.update({key: found[key] for key in ("checks", "review", "preflight")})
    return [found["reasons"] for found in answers]


def status_on(slug, sha: str, context: str, trust) -> dict:
    """What the newest status of this context that counts says on a commit, as decision.py describes it."""
    return decision.ask([decision.about_status(sha, gh.statuses(slug, sha), context, trust)])[0]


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
