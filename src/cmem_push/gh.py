"""A thin wrapper over the gh binary (CMEM_PUSH_GH). Every call returns parsed data or raises GhError.

Repos are named by slug ("owner/name"), so no call depends on the current directory.
"""
import contextlib
import json
import re
import os

from . import CmemError, proc

PR_FIELDS = ("number,title,body,url,state,isDraft,author,baseRefName,headRefName,headRefOid,"
             "mergeable,labels")
PR_LIMIT = 1000  # pr_list asks for this many and fails when it gets them, so a cut-off list is never used
PERMISSIONS = ("admin", "maintain", "write", "triage", "read", "none")
PR_STATES = ("open", "closed", "merged", "all")
MERGE_METHODS = ("merge", "squash", "rebase")
STATUS_STATES = ("error", "failure", "pending", "success")
TIMEOUT = 120  # seconds for one gh call; a gh that hangs is a failed call


class GhError(CmemError):
    """gh could not answer. missing is True when the binary is absent, False when the call failed."""

    def __init__(self, message: str, missing: bool = False, code: int = 0, stderr: str = ""):
        super().__init__(message, exit_code=3)
        self.missing, self.code, self.stderr = missing, code, stderr


def binary() -> str:
    return os.environ.get("CMEM_PUSH_GH") or "gh"


def run(args, input=None) -> str:
    """Run gh with args and return its stdout."""
    result = proc.run([binary(), *map(str, args)], input=input, timeout=TIMEOUT)
    if result.missing:
        raise GhError(f"gh not found: {binary()}", missing=True)
    if not result.ok:
        shown = " ".join(map(str, args[:2]))
        raise GhError(f"gh {shown} failed ({result.code}): {result.err.strip()}", code=result.code,
                      stderr=result.err)
    return result.out


@contextlib.contextmanager
def _shape(what):
    """gh answered with JSON, but not the JSON this call reads: that is a failed call, not a crash."""
    try:
        yield
    except (KeyError, TypeError, AttributeError) as exc:
        raise GhError(f"gh gave an unexpected answer for {what}: {type(exc).__name__} {exc}") from None


def _json(text: str):
    """Parse gh output. --paginate prints one JSON document per page; lists are joined."""
    decoder, docs, pos, text = json.JSONDecoder(), [], 0, text.strip()
    try:
        while pos < len(text):
            doc, pos = decoder.raw_decode(text, pos)
            docs.append(doc)
            pos += len(text[pos:]) - len(text[pos:].lstrip())
    except ValueError as exc:
        raise GhError(f"gh printed something that is not JSON: {exc}") from None
    if not docs:  # an empty list is "[]"; no output at all is a call that did not answer
        raise GhError("gh printed nothing where JSON was expected")
    if len(docs) == 1:
        return docs[0]
    return [item for doc in docs for item in (doc if isinstance(doc, list) else [doc])]


_SEGMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\[\]-]*$")


def _seg(value, what) -> str:
    """One piece of an API path. A slash, a query or dots in it would point the call at another endpoint."""
    value = str(value)
    if not _SEGMENT.match(value) or ".." in value:
        raise GhError(f"refusing {what} {value!r}: it would change which GitHub endpoint is called")
    return value


def _repo(slug) -> str:
    owner, _, name = str(slug).partition("/")
    return f"{_seg(owner, 'the repo owner')}/{_seg(name, 'the repo name')}"


def api(path, method="GET", fields=None, paginate=False):
    """gh api path. String fields go as -f, other values as typed -F."""
    path = str(path)
    if (not path or path.startswith("-") or ".." in path or "://" in path
            or any(c.isspace() or ord(c) < 32 for c in path)):
        raise GhError(f"refusing the API path {path!r}: not a plain path under the GitHub API")
    args = ["api", path]
    if method != "GET" or fields:
        args += ["--method", method]
    for key, value in (fields or {}).items():
        if isinstance(value, (list, dict)):
            raise ValueError(f"gh api field {key!r}: only strings, numbers, true, false and null can be sent")
        args += ["-f", f"{key}={value}"] if isinstance(value, str) else ["-F", f"{key}={json.dumps(value)}"]
    return _json(run(args + (["--paginate"] if paginate else [])))


def current_user() -> str:
    found = api("user")
    with _shape("the signed-in user"):
        return found["login"]


def default_branch(slug) -> str:
    found = api(f"repos/{_repo(slug)}")
    with _shape("the repo"):
        return _text(found["default_branch"], "the default branch")


def _pr(ref) -> str:
    """A PR number, branch or URL as one gh argument. A branch can be named --admin: never pass that on."""
    ref = "" if ref is None else str(ref)
    if not ref.strip() or ref.startswith("-") or any(c.isspace() or ord(c) < 32 for c in ref):
        raise GhError(f"refusing the PR reference {ref!r}: gh would read it as a flag, or as no PR at all")
    return ref


def _branch(name, what) -> str:
    """A branch name as one gh argument: nothing gh could read as a flag, no spaces or control characters."""
    name = "" if name is None else str(name)
    if (not name or name.startswith("-") or ".." in name
            or any(c.isspace() or ord(c) < 32 or c in ":~^?*[\\" for c in name)):  # owner:branch, a revision
        raise GhError(f"refusing {what} {name!r}: not a branch name gh can be given safely")
    return name


def _text(value, what) -> str:
    if not isinstance(value, str) or not value:
        raise GhError(f"gh gave an unexpected answer for {what}: {value!r}, not text")
    return value


def _title(title) -> str:
    title = "" if title is None else str(title)
    if not title.strip() or title.startswith("-"):
        raise GhError(f"refusing the PR title {title!r}: empty, or gh could read it as a flag")
    return title


def _fields(fields) -> str:
    if not isinstance(fields, str) or not re.fullmatch(r"[A-Za-z]+(,[A-Za-z]+)*", fields):
        raise GhError(f"refusing the field list {fields!r}: want names joined by commas")
    return fields


def pr_view(slug, ref, fields=PR_FIELDS) -> dict:
    """One PR by number, branch or URL."""
    return _json(run(["pr", "view", _pr(ref), "--repo", _repo(slug), "--json", _fields(fields)]))


def pr_list(slug, base=None, head=None, state="open", fields=PR_FIELDS) -> list[dict]:
    if state not in PR_STATES:
        raise GhError(f"refusing the PR state {state!r}: must be one of {PR_STATES}")
    args = ["pr", "list", "--repo", _repo(slug), "--state", state]
    args += ["--base", _branch(base, "the base branch")] if base is not None else []
    args += ["--head", _branch(head, "the head branch")] if head is not None else []
    found = _json(run(args + ["--json", _fields(fields), "--limit", PR_LIMIT]))
    if not isinstance(found, list):
        raise GhError(f"gh gave an unexpected answer for the PR list: {type(found).__name__}, not a list")
    if len(found) >= PR_LIMIT:
        raise GhError(f"gh pr list returned {PR_LIMIT} PRs, its limit, so some may be missing")
    return found


def pr_create(slug, base, head, title, body, draft=False) -> str:
    """Open a PR and return its URL."""
    args = ["pr", "create", "--repo", _repo(slug), "--base", _branch(base, "the base branch"),
            "--head", _branch(head, "the head branch"), "--title", _title(title), "--body-file", "-"]
    url = run(args + (["--draft"] if draft else []), input=body).strip()
    if not url.lower().startswith("http"):  # gh exits 0 and prints the URL: nothing printed is not a PR
        raise GhError("gh printed no URL after opening the PR, so no PR is known to exist")
    return url


def pr_edit(slug, number, title=None, body=None) -> None:
    args = ["pr", "edit", _pr(number), "--repo", _repo(slug)] + (["--title", _title(title)] if title is not None else [])
    run(args + (["--body-file", "-"] if body is not None else []), input=body)


def pr_merge(slug, number, sha, method="squash") -> None:
    """Merge a PR only while its head is still sha, so a commit pushed after the checks is never merged."""
    if method not in MERGE_METHODS:
        raise ValueError(f"merge method must be one of {MERGE_METHODS}")
    if not sha:
        raise ValueError("pr_merge needs the head sha that was checked")
    if not re.fullmatch(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}", str(sha)):
        raise GhError(f"refusing to merge at {sha!r}: not a full commit id")
    run(["pr", "merge", _pr(number), "--repo", _repo(slug), f"--{method}", "--match-head-commit", sha])


def pr_comment(slug, number, body) -> None:
    run(["pr", "comment", _pr(number), "--repo", _repo(slug), "--body-file", "-"], input=body)


def pr_comments(slug, number) -> list[dict]:
    comments = api(f"repos/{_repo(slug)}/issues/{_seg(number, 'the PR number')}/comments", paginate=True)
    if not isinstance(comments, list):
        raise GhError(f"gh gave an unexpected answer for the comments: {type(comments).__name__}, not a list")
    with _shape("the comments"):
        return [{"id": c["id"], "author": (c.get("user") or {}).get("login", ""), "body": c.get("body") or "",
                 "created_at": c.get("created_at", "")} for c in comments]


def pr_labels(slug, number) -> list[str]:
    found = pr_view(slug, number, "labels")
    with _shape("the PR labels"):
        return [label["name"] for label in found["labels"]]


def pr_mergeable(slug, number) -> str:
    """MERGEABLE, CONFLICTING or UNKNOWN."""
    found = pr_view(slug, number, "mergeable")
    with _shape("the PR mergeable state"):
        return _text(found["mergeable"], "the PR mergeable state")


def _job_of(check):
    """The Actions run this check is a job of, or None. A workflow can make a check through the API under
    any name and with any link, so the job the link names must be this very check."""
    link = re.search(r"/actions/runs/(\d+)/job/(\d+)$", str(check.get("details_url") or ""))
    if link and (check.get("app") or {}).get("slug") == "github-actions" and link[2] == str(check.get("id")):
        return int(link[1])
    return None


def check_runs(slug, sha) -> list[dict]:
    """Every check run on sha. All pages are read, so a failing run past the first 100 still shows. One
    that is a GitHub Actions job also has "run", the id of its workflow run."""
    pages = api(f"repos/{_repo(slug)}/commits/{_seg(sha, 'the commit')}/check-runs?per_page=100", paginate=True)
    pages = pages if isinstance(pages, list) else [pages]
    if not pages or not all(isinstance(page, dict) and isinstance(page.get("check_runs"), list) for page in pages):
        raise GhError("gh gave an unexpected answer for check runs: not an object with a check_runs list")
    with _shape("check runs"):
        runs = [run for page in pages for run in page["check_runs"]]
    counted = pages[0].get("total_count")
    if isinstance(counted, int) and not isinstance(counted, bool) and len(runs) < counted:
        raise GhError(f"gh returned {len(runs)} of {counted} check runs, so some may be missing")
    with _shape("check runs"):
        return [{"name": r["name"], "status": r["status"], "conclusion": r.get("conclusion"),
                 **({"run": _job_of(r)} if _job_of(r) else {})} for r in runs]


def statuses(slug, sha) -> list[dict]:
    """Commit statuses for sha, newest first, each with the login that created it."""
    found = api(f"repos/{_repo(slug)}/commits/{_seg(sha, 'the commit')}/statuses?per_page=100", paginate=True)
    with _shape("commit statuses"):
        return [{"context": s["context"], "state": s["state"], "description": s.get("description") or "",
                 "creator": (s.get("creator") or {}).get("login", ""), "created_at": s.get("created_at", "")}
                for s in found]


def set_status(slug, sha, context, state, description="") -> None:
    if state not in STATUS_STATES:
        raise ValueError(f"status state must be one of {STATUS_STATES}")
    context = "" if context is None else str(context)
    if not context.strip() or any(c in "\r\n\t" or ord(c) < 32 for c in context):
        raise GhError(f"refusing the status name {context!r}: empty, or it holds a line break")
    api(f"repos/{_repo(slug)}/statuses/{_seg(sha, 'the commit')}", "POST",
        {"state": state, "context": context, "description": " ".join(str(description or "").split())[:140]})


def open_issues(slug) -> list[dict]:
    """Every open issue, without the pull requests GitHub lists among them. "ours": its author belongs to the repo."""
    found = api(f"repos/{_repo(slug)}/issues?state=open&per_page=100", paginate=True)
    with _shape("the open issues"):
        return [{"number": issue["number"], "body": issue["body"] or "",
                 "ours": issue["author_association"] in ("OWNER", "MEMBER", "COLLABORATOR")}
                for issue in found if "pull_request" not in issue]


def create_issue(slug, title, body) -> int:
    """File an issue and return its number."""
    made = api(f"repos/{_repo(slug)}/issues", "POST", {"title": title, "body": body})
    with _shape("the new issue"):
        number = made["number"]
    if type(number) is not int or number < 1:
        raise GhError(f"gh gave an unexpected answer for the new issue: its number is {number!r}")
    return number


def permission(slug, login) -> str:
    """One of PERMISSIONS. GitHub's older answer names only admin, write, read and none."""
    found = api(f"repos/{_repo(slug)}/collaborators/{_seg(login, 'the login')}/permission")
    with _shape("the permission"):
        level = found["permission"]
    if level not in PERMISSIONS:
        raise GhError(f"gh gave an unexpected answer for the permission: {level!r}")
    return level
