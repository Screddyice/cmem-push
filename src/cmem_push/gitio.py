"""Git through the git binary: repo root, origin slug, refs, diffs, worktrees, fetch and push."""
import posixpath
import re
from pathlib import Path

from . import CmemError, proc

_SLUG = re.compile(r"^(?:[a-z+]+://(?:[^@/]+@)?[^/]+/|[^@/\s]+@[^:/\s]+:)([^/\s]+)/([^/\s]+?)(?:\.git)?/?$")


class GitError(CmemError):
    pass


def run(repo, *args) -> proc.Result:
    """Run git in repo and return the Result, whatever the exit code."""
    return proc.run(["git", *map(str, args)], cwd=repo)


def _plain(*names) -> None:
    """Refuse a ref, remote or path git would read as an option. A branch can be named --output=x."""
    for name in names:
        if str(name).startswith("-"):
            raise GitError(f"refusing {str(name)!r}: git would read it as an option, not a name")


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
    said = result.err.strip()  # a broken config or an unsafe owner is not the same as no repo: say which
    raise GitError(f"not a git repository: {path}" + ("" if "not a git repository" in said else f" ({said})"),
                   exit_code=2)


def parse_slug(url: str) -> str | None:
    """owner/name from an https or ssh remote URL, or None."""
    found = _SLUG.match(url.strip())
    return f"{found[1]}/{found[2]}" if found else None


def _answer(result, what) -> str:
    """stdout of a git question whose exit 1 means "no": anything else that failed is an error, not a no."""
    if result.missing:
        raise GitError("git not found")
    if result.code not in (0, 1):
        raise GitError(f"cannot read {what}: {result.err.strip()}")
    return result.out.strip() if result.ok else ""


def origin_url(repo) -> str:
    """The origin remote's URL as configured, or "" when there is none. A git that failed is an error."""
    return _answer(run(repo, "config", "--get", "remote.origin.url"), "the origin remote")


def origin_slug(repo) -> str:
    slug = parse_slug(origin_url(repo))
    if not slug:
        raise GitError(f"no origin remote with an owner/name URL in {repo}", exit_code=2)
    return slug


def branch(repo) -> str | None:
    """The current branch, or None on a detached HEAD. A git that failed is an error, never "detached"."""
    return _answer(run(repo, "symbolic-ref", "--short", "-q", "HEAD"), "the current branch") or None


def head_sha(repo, ref="HEAD") -> str:
    _plain(ref)
    return git(repo, "rev-parse", "--verify", f"{ref}^{{commit}}")


def ref_exists(repo, ref) -> bool:
    """Whether ref names a commit. A git that could not look is an error, never "no such ref"."""
    _plain(ref)
    result = run(repo, "rev-parse", "--verify", "-q", f"{ref}^{{commit}}")
    _answer(result, f"whether {ref} exists")
    return result.ok


def _entries(repo, ref, path) -> list[str]:
    """What the commit ref holds at path, as ls-tree lists it: [] when nothing is there. Only ls-tree can
    tell: cat-file and show exit 128 both for a path that is not there and for a git that failed."""
    _plain(ref)
    path = posixpath.normpath(path)
    if path == ".." or path.startswith(("../", "/")):  # outside the repo, which git calls an error
        return []
    listed = git(repo, "--literal-pathspecs", "ls-tree", "--full-tree", "-z", ref, "--", path)
    return [entry for entry in listed.split("\0") if entry]


def has_path(repo, ref, path) -> bool:
    """Whether the commit ref holds a file or folder at path (from the repo root)."""
    return bool(_entries(repo, ref, path))


def read_file(repo, ref, path) -> str | None:
    """The text of a file as the commit ref has it, or None when ref holds no file there."""
    entries = _entries(repo, ref, path)
    _, kind, blob = entries[0].partition("\t")[0].split() if len(entries) == 1 else ("", "", "")
    if kind != "blob":  # nothing, a folder or a submodule
        return None
    shown = run(repo, "cat-file", "blob", blob)
    if not shown.ok:
        raise GitError(f"cannot read {path} on {ref}: {shown.err.strip()}")
    return shown.out


def merge_base(repo, a, b) -> str:
    _plain(a, b)
    return git(repo, "merge-base", a, b)


def is_ancestor(repo, a, b) -> bool:
    _plain(a, b)
    result = run(repo, "merge-base", "--is-ancestor", a, b)
    if result.code not in (0, 1):
        raise GitError(f"cannot compare {a} and {b}: {result.err.strip()}")
    return result.ok


def _diff(repo, a, b, *options) -> str:
    """git diff the same for everyone: no colour and no external diff tool from the person's config."""
    _plain(a, b)
    return git(repo, "diff", "--no-color", "--no-ext-diff", *options, a, b)


def diff_text(repo, a, b) -> str:
    return _diff(repo, a, b)


def diff_stat(repo, a, b) -> str:
    return _diff(repo, a, b, "--stat")


def diff_names(repo, a, b) -> list[str]:
    """Changed paths as they are on disk. -z stops git quoting names that are not plain ASCII."""
    return [name for name in _diff(repo, a, b, "--name-only", "-z").split("\0") if name]


def is_dirty(repo) -> bool:
    return bool(git(repo, "status", "--porcelain"))


def worktree_add(repo, path, ref) -> Path:
    """A detached work tree of ref at path."""
    _plain(path, ref)
    git(repo, "worktree", "add", "-q", "--detach", path, ref)
    return Path(path)


def worktree_remove(repo, path) -> None:
    _plain(path)
    git(repo, "worktree", "remove", "--force", path)


def fetch(repo, remote="origin", *refs) -> None:
    _plain(remote, *refs)
    git(repo, "fetch", "-q", "--prune", remote, *refs)


def push(repo, refspec, remote="origin", lease=None) -> None:
    """Push refspec ("source:branch") as a fast-forward. It never deletes a branch or rewrites one.

    lease="branch:sha" pushes only if the remote branch is still at sha. With a lease git would also
    replace history, so the source must contain sha or nothing is pushed. git checks a lease only on
    the branch it names, so that must be the branch being pushed to.
    """
    source, colon, target = refspec.partition(":")
    _plain(remote, source, target)
    if not source or source.startswith("+"):
        raise GitError(f"refusing to push {refspec!r}: it would delete or overwrite a branch")
    if (colon and not target) or target.startswith("+") or ":" in target:
        raise GitError(f"refusing to push {refspec!r}: the target must be one branch name")
    options = []
    if lease:
        branch, _, sha = lease.partition(":")
        if not branch or not sha:
            raise GitError(f'a push lease must be "branch:sha", not {lease!r}')
        if branch.removeprefix("refs/heads/") != (target or source).removeprefix("refs/heads/"):
            raise GitError(f"the lease is on {branch} but the push goes to {target or source}")
        if not is_ancestor(repo, sha, source):
            raise GitError(f"refusing to push {source} over {branch}: it does not contain {sha}")
        options = [f"--force-with-lease={lease}"]
    git(repo, "push", "-q", *options, remote, refspec)
