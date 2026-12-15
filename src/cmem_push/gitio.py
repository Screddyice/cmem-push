"""Git through the git binary: repo root, origin slug, refs, diffs, worktrees, fetch and push."""
import re
from pathlib import Path

from . import CmemError, proc

_SLUG = re.compile(r"^(?:[a-z+]+://(?:[^@/]+@)?[^/]+/|[^@/\s]+@[^:/\s]+:)([^/\s]+)/([^/\s]+?)(?:\.git)?/?$")


class GitError(CmemError):
    pass


def run(repo, *args) -> proc.Result:
    """Run git in repo and return the Result, whatever the exit code."""
    return proc.run(["git", *map(str, args)], cwd=repo)


def git(repo, *args) -> str:
    """Run git in repo and return stdout without the trailing newline. Raises GitError on failure."""
    result = run(repo, *args)
    if not result.ok:
        shown = " ".join(map(str, args[:2]))
        raise GitError("git not found" if result.missing else f"git {shown} failed: {result.err.strip()}")
    return result.out.rstrip("\n")


def root(path=".") -> Path:
    if not Path(path).is_dir():
        raise GitError(f"no such directory: {path}", exit_code=2)
    result = run(path, "rev-parse", "--show-toplevel")
    if result.ok:
        return Path(result.out.strip())
    if result.missing:
        raise GitError("git not found")
    raise GitError(f"not a git repository: {path}", exit_code=2)


def parse_slug(url: str) -> str | None:
    """owner/name from an https or ssh remote URL, or None."""
    found = _SLUG.match(url.strip())
    return f"{found[1]}/{found[2]}" if found else None


def origin_slug(repo) -> str:
    slug = parse_slug(run(repo, "config", "--get", "remote.origin.url").out)
    if not slug:
        raise GitError(f"no origin remote with an owner/name URL in {repo}", exit_code=2)
    return slug


def branch(repo) -> str | None:
    """The current branch, or None on a detached HEAD."""
    return run(repo, "symbolic-ref", "--short", "-q", "HEAD").out.strip() or None


def head_sha(repo, ref="HEAD") -> str:
    return git(repo, "rev-parse", "--verify", f"{ref}^{{commit}}")


def ref_exists(repo, ref) -> bool:
    return run(repo, "rev-parse", "--verify", "-q", f"{ref}^{{commit}}").ok


def merge_base(repo, a, b) -> str:
    return git(repo, "merge-base", a, b)


def is_ancestor(repo, a, b) -> bool:
    result = run(repo, "merge-base", "--is-ancestor", a, b)
    if result.code not in (0, 1):
        raise GitError(f"cannot compare {a} and {b}: {result.err.strip()}")
    return result.ok


def _diff(repo, *args) -> str:
    """git diff the same for everyone: no colour and no external diff tool from the person's config."""
    return git(repo, "diff", "--no-color", "--no-ext-diff", *args)


def diff_text(repo, a, b) -> str:
    return _diff(repo, a, b)


def diff_stat(repo, a, b) -> str:
    return _diff(repo, "--stat", a, b)


def diff_names(repo, a, b) -> list[str]:
    """Changed paths as they are on disk. -z stops git quoting names that are not plain ASCII."""
    return [name for name in _diff(repo, "--name-only", "-z", a, b).split("\0") if name]


def is_dirty(repo) -> bool:
    return bool(git(repo, "status", "--porcelain"))


def worktree_add(repo, path, ref) -> Path:
    """A detached work tree of ref at path."""
    git(repo, "worktree", "add", "-q", "--detach", path, ref)
    return Path(path)


def worktree_remove(repo, path) -> None:
    git(repo, "worktree", "remove", "--force", path)


def fetch(repo, remote="origin", *refs) -> None:
    git(repo, "fetch", "-q", "--prune", remote, *refs)


def push(repo, refspec, remote="origin", lease=None) -> None:
    """Push refspec. lease="branch:sha" pushes only if the remote branch is still at sha.

    With a lease git also allows an update that is not a fast-forward, so check ancestry first.
    """
    git(repo, "push", "-q", *([f"--force-with-lease={lease}"] if lease else []), remote, refspec)
