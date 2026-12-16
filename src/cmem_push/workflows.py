"""GitHub Actions runs on a commit: which checks are only this tool's own scheduled jobs, and starting
the repo's CI on a commit that got none."""
import time

from . import gh

FOLDER = ".github/workflows/"
OWN = ("to-staging.yml", "staging-to-production.yml")  # the scheduled workflows `init` copies into a repo
BY_SCHEDULE = ("schedule", "workflow_dispatch")  # how those two start; a pull request can start neither way
ASKS, WAIT = 3, 5.0  # how often a commit that just landed is asked for its CI run, and the seconds between


def on_commit(slug, sha) -> list[dict]:
    """Every Actions run on sha as {"id", "file", "event"}. file is the workflow's name in .github/workflows."""
    pages = gh.api(f"repos/{gh._repo(slug)}/actions/runs?head_sha={gh._seg(sha, 'the commit')}&per_page=100",
                   paginate=True)
    pages = pages if isinstance(pages, list) else [pages]
    with gh._shape("the workflow runs of a commit"):
        runs = [run for page in pages for run in page["workflow_runs"]]
        counted = pages[0]["total_count"] if pages else None
        found = [{"id": run["id"], "file": run["path"].split("@")[0].removeprefix(FOLDER), "event": run["event"]}
                 for run in runs]
    if counted is None or len(found) < counted:
        raise gh.GhError(f"gh gave an unexpected answer: {len(found)} of {counted} workflow runs of a commit")
    return found


def checks_of_code(slug, sha) -> list[dict]:
    """gh.check_runs without the jobs of this tool's own scheduled workflows.

    GitHub lists a scheduled run as a check on the commit the default branch is at, where it says how
    `stage` or `promote` went and nothing about the code. Left in, a failed one would hold the base red
    until someone re-ran it, and a green one would stand in for CI that never ran. A job is left out
    only when the run it belongs to is of one of the OWN files and was started by the schedule or by
    hand. Its name is never looked at, and a run a pull request started always counts."""
    found = gh.check_runs(slug, sha)
    if not any("run" in check for check in found):
        return found
    own = {run["id"] for run in on_commit(slug, sha) if run["file"] in OWN and run["event"] in BY_SCHEDULE}
    return [check for check in found if check.get("run") not in own]


def start_ci(slug, file, branch, sha, asks=ASKS, sleep=time.sleep) -> bool:
    """Start the CI workflow on the branch, whose tip is sha, unless sha has a run of it. True when GitHub
    took the request. A push made with a person's token starts CI itself, and that run may show up a few
    seconds late, so it is asked for `asks` times before a second one is started beside it."""
    for left in reversed(range(asks)):
        if any(run["file"] == file for run in on_commit(slug, sha)):
            return False
        if left:
            sleep(WAIT)
    # gh.run, not gh.api: GitHub may answer a dispatch with no text at all
    gh.run(["api", f"repos/{gh._repo(slug)}/actions/workflows/{gh._seg(file, 'the CI workflow')}/dispatches",
            "--method", "POST", "-f", f"ref={gh._branch(branch, 'the base branch')}"])
    return True
