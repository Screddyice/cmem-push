"""Escapes: merged PRs that were later reverted, or followed soon by a fix to the same code. The
escapes section of `bench`.

This is a heuristic and every answer says so. It reads commit subjects and changed files on one
branch; it cannot tell a fix for the PR from a fix that happens to touch the same file.

    found = escapes(read(repo, ref, start), days)
"""
import re
from datetime import datetime, timedelta, timezone

from . import CmemError, gitio
from .paths import LOCKFILES

FORMAT = "%x01%H%x00%ct%x00%s%x00%b%x02"  # one record per commit; the changed files follow it
_SQUASH = re.compile(r"\(#(\d+)\)$")                 # "Add notes (#12)": a squash or rebase merge
_MERGE = re.compile(r"Merge pull request #(\d+)\b")  # a merge commit
_FIX = re.compile(r"(fix|hotfix|bugfix)\b", re.I)    # "fix:", "fix(scope):", "Fix the ...", "hotfix: ..."
_REVERTS = re.compile(r"This reverts commit ([0-9a-f]+)")


def read(repo, ref: str, start: datetime) -> list[dict]:
    """The commits on ref since start, oldest first, each with the files it changed against its first
    parent. Raises when git cannot read the branch: a log that could not be read is not "no escapes"."""
    text = gitio.git(repo, "-c", "core.quotePath=false", "log", "--first-parent", "-m", "--name-only", "--no-renames",
                     f"--since={start.isoformat()}", f"--format={FORMAT}", ref, "--")
    return parse(text)[::-1]


def parse(text: str) -> list[dict]:
    """The commits in git log output made with FORMAT and --name-only, in the order git gave them."""
    commits = []
    for record in text.split("\x01")[1:]:
        head, _, names = record.partition("\x02")
        try:
            sha, stamp, subject, body = head.split("\x00", 3)
            at = datetime.fromtimestamp(int(stamp), timezone.utc)
        except ValueError:
            raise CmemError(f"cannot read the git log: a commit record is not in the expected form ({head[:60]!r})") from None
        commits.append({"sha": sha, "at": at, "subject": subject, "body": body,
                        "files": [name for name in names.splitlines() if name]})
    return commits


def _pr(subject: str):
    found = _MERGE.match(subject) or _SQUASH.search(subject)
    return int(found[1]) if found else None


def merged(commits) -> list[dict]:
    """The commits that merged a PR, each with its "pr" number."""
    return [{**commit, "pr": _pr(commit["subject"])} for commit in commits if _pr(commit["subject"]) is not None]


def _code(files) -> set:
    """Files that say something about what a change touched: docs and lockfiles are in nearly every PR."""
    return {name for name in files if not name.lower().endswith(".md") and name.rpartition("/")[2] not in LOCKFILES}


def escapes(commits, days: int) -> dict:
    """Which merged PRs escaped. A PR is counted once: as "reverted" when a later commit names its
    commit ("This reverts commit ...") or quotes its subject, whenever that happened; otherwise as
    "fixed" when a later commit within days whose subject starts with fix touches code it touched."""
    ordered = sorted(commits, key=lambda commit: commit["at"])  # stable: same-second commits keep their order
    place = {commit["sha"]: at for at, commit in enumerate(ordered)}
    landed, out = merged(ordered), []
    for pr in landed:
        later = ordered[place[pr["sha"]] + 1:]
        undo = next((commit for commit in later if pr["sha"] in _REVERTS.findall(commit["body"])
                     or commit["subject"].startswith(f'Revert "{pr["subject"]}"')), None)
        fix = next((commit for commit in later if commit["at"] - pr["at"] <= timedelta(days=days)
                    and _FIX.match(commit["subject"]) and _code(commit["files"]) & _code(pr["files"])), None)
        by = undo or fix
        if by:
            out.append({"pr": pr["pr"], "sha": pr["sha"], "kind": "reverted" if undo else "fixed", "by": by["sha"],
                        "by_subject": by["subject"], "days": round((by["at"] - pr["at"]).total_seconds() / 86400, 1),
                        "files": sorted(_code(by["files"]) & _code(pr["files"]))})
    return {"heuristic": True, "escape_days": days, "merged": len(landed), "escaped": out,
            "share": len(out) / len(landed) if landed else None}
