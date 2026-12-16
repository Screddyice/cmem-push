"""Restacking: after a squash or a rebase rewrote the commits of a landed PR, the PR stacked on it is
put on the base with one new commit on its own branch. The branch is never rewritten or force-pushed."""
from . import gitio, landing


def needed(repo, parent_sha: str, base_ref: str) -> bool:
    """True when the parent's own commits are not on the base: a squash or a rebase wrote new ones."""
    return not gitio.is_ancestor(repo, parent_sha, base_ref)


def onto(repo, facts: dict, parent: dict, base: str) -> tuple[str | None, str]:
    """Put the PR on the base tip. Returns (the new head, "") or (None, why not).

    The new commit has the old head and the base tip as parents. Its tree is a three-way merge that
    starts from the parent PR's head, the commit this PR really grew from: started from the old base,
    as a plain merge would, every line both PRs touched is a conflict.
    """
    for pr in (facts, parent):
        moved = landing.fetch_head(repo, pr)
        if moved:
            return None, f"cannot be restacked: #{pr['number']}: {moved}"
    head, tip = facts["sha"], gitio.head_sha(repo, f"origin/{base}")
    tried = gitio.run(repo, "merge-tree", "--write-tree", "--name-only", f"--merge-base={parent['sha']}", head, tip)
    if tried.code == 1:
        files = tried.out.split("\n\n")[0].splitlines()[1:]
        return None, (f"cannot be restacked on {base} after #{parent['number']} landed: conflicts in "
                      f"{', '.join(files)}: left for resolve")
    if not tried.ok:
        raise gitio.GitError("git not found" if tried.missing else f"git merge-tree failed: {tried.err.strip()}")
    try:
        commit = gitio.git(repo, "commit-tree", tried.out.split()[0], "-p", head, "-p", tip, "-m",
                           f"Restack on {base} after #{parent['number']} landed")
        gitio.push(repo, f"{commit}:refs/heads/{facts['head']}", lease=f"refs/heads/{facts['head']}:{head}")
    except gitio.GitError as failed:
        return None, f"could not be restacked on {base}: {failed}"
    return commit, ""
