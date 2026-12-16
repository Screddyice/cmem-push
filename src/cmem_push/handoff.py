"""A pull request of ours that is over the size limit is handed to `pr --split`, not reviewed in pieces.

    if handoff.wanted(pr, opts) and handoff.over(cfg, repo, start, sha):
        made = handoff.split(args, pr)       # Split(parts=[21, 22]) or Split([], why="...")

`pr --split` turns the branch into a stack of small pull requests, each proven on its own, and the
parts are reviewed instead. Pieces are for a contributor's branch, which this tool may not restack.
The pr command is looked up only when it is needed: a build without it says so and the review goes
on here. It runs as its own process, in a work tree of the pull request's branch, so it keeps its own
ledger row and this folder is not touched.
"""
import contextlib
import importlib
import json
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from . import gitio, modes, paths, proc

SECONDS = 3600  # pr --split runs the repo's tests for every part


@dataclass
class Split:
    parts: list = field(default_factory=list)  # the stack's pull request numbers, bottom first
    why: str = ""                              # with no parts: why there is no stack


class _Cannot(Exception):
    pass


def wanted(pr, opts) -> bool:
    """Only for a branch this tool may push to, in a run that may open pull requests."""
    return not pr.get("isCrossRepository") and opts.publish and opts.mode == modes.FULL


def excluded(cfg) -> list:
    """What the size count leaves out besides lockfiles: limits.exclude and generated files."""
    return [*cfg.limits.exclude, *(entry if isinstance(entry, str) else entry["glob"] for entry in cfg.paths.generated)]


def over(cfg, repo, start, sha) -> bool:
    size = paths.measure(repo, start, sha, excluded(cfg))
    return bool(paths.size_gate(size, cfg.limits.diff_bytes, cfg.limits.files))


def split(args, pr) -> Split:
    try:
        if not hasattr(importlib.import_module("cmem_push.commands.pr"), "register"):
            raise ImportError
    except ImportError:
        return Split(why="`pr --split` is not in this build")
    try:
        with _checkout(args, pr["headRefName"], pr["headRefOid"]) as tree:
            done = proc.run([sys.executable, "-m", "cmem_push", "pr", "--split", "--repo", str(tree), "--json"],
                            timeout=SECONDS)
    except _Cannot as stop:
        return Split(why=str(stop))
    try:
        answer = json.loads(done.out)
    except ValueError:
        answer = {}
    answer = answer if isinstance(answer, dict) else {}
    if done.timed_out or not done.ok:
        said = answer.get("error") or (done.err.strip().splitlines() or ["it gave no reason"])[-1]
        return Split(why=f"`pr --split` ended with exit {done.code}: {said}")
    parts = (answer.get("split") or {}).get("parts") or []
    if len(parts) < 2:
        return Split(why="`pr --split` made no stack: the change could not be split into parts that pass on their own")
    numbers = [(part.get("pull_request") or {}).get("number") for part in parts]
    for at, number in enumerate(numbers, 1):
        if not isinstance(number, int):
            return Split(why=f"`pr --split` opened no pull request for part {at}")
    return Split(numbers)


@contextlib.contextmanager
def _checkout(args, branch, sha):
    """A folder with the pull request's branch checked out at its head: this one, or a work tree."""
    repo = args.repo
    try:
        gitio._plain(branch, sha)  # a contributor names the branch: one git reads as an option picks the wrong tree
    except gitio.GitError as refused:
        raise _Cannot(str(refused)) from None
    if gitio.branch(repo) == branch and gitio.head_sha(repo) == sha:  # now: args has where it was when the run started
        yield repo
        return
    there = gitio.ref_exists(repo, f"refs/heads/{branch}")
    if there and gitio.git(repo, "rev-parse", f"refs/heads/{branch}") != sha:
        raise _Cannot(f"the local branch {branch} is not at the pull request's head")
    tree = Path(tempfile.mkdtemp(prefix="cmem-split-")) / "tree"
    # --force: another work tree may have the branch checked out. It is at the head, and nothing here moves it.
    added = gitio.run(repo, "worktree", "add", "-q", "--force", tree, branch) if there else \
        gitio.run(repo, "worktree", "add", "-q", "-b", branch, tree, sha)
    if not added.ok:
        shutil.rmtree(tree.parent, ignore_errors=True)
        raise _Cannot(f"no work tree of {branch} could be made: {(added.err.strip().splitlines() or ['git failed'])[-1]}")
    try:
        yield tree
    finally:
        gitio.run(repo, "worktree", "remove", "--force", tree)
        shutil.rmtree(tree.parent, ignore_errors=True)
        if not there and gitio.run(repo, "rev-parse", f"refs/heads/{branch}").out.strip() == sha:
            gitio.run(repo, "branch", "-D", branch)  # the branch this run made, still at the head origin has
