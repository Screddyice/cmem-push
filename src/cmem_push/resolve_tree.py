"""resolve's worktree: a clean checkout of the PR head with the base merged in.

    tree = resolve_tree.prepare(repo, number, head_sha, base_sha, cfg["paths"]["generated"])
    tree.conflicts            # paths a model has to resolve; empty when git merged everything itself
    resolve_tree.conflict_hunks(tree)       # the conflicted regions, for the diagnosis
    resolve_tree.conclude(tree)             # after the conflicts are resolved: the merge commit

The base comes in with a merge commit, never a rebase, so the author's commits stay as they are.
Every paths.generated file the PR changed is restored from the base (or removed when the PR added
it) in one commit, and each becomes a gap: the edit belongs in the file's source. A conflict in a
generated file takes the base's version without a model. Nothing here touches the person's own
checkout or any branch: the work is on a detached HEAD in a worktree under CMEM_PUSH_HOME.
"""
import hashlib
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from . import config, gitio, paths

RESTORE = "Restore generated files from the base"
MARKER = re.compile(r"^(<{7}|>{7}|\|{7})( |$)")
_OPEN, _CLOSE = "<<<<<<<", ">>>>>>>"


@dataclass
class Tree:
    path: Path
    head: str                  # the PR head the work started from
    base: str                  # the base commit merged in
    fork: str                  # where the PR left the base
    generated: list            # the paths.generated globs
    merge: str | None = None   # the merge commit, once there is one
    up_to_date: bool = False   # the head already had the base: no merge commit was needed
    conflicts: list = field(default_factory=list)
    was_conflicted: list = field(default_factory=list)  # the same list, kept after the conflicts are resolved
    auto: dict = field(default_factory=dict)      # path -> blob for every file git settled on its own in the merge
    restored: list = field(default_factory=list)  # generated files put back to the base's version, or removed
    gaps: list = field(default_factory=list)      # one "move this edit to its source" per restored file


def where(repo, number) -> Path:
    key = hashlib.sha1(str(Path(repo).resolve()).encode()).hexdigest()[:8]
    return config.home() / config.channel() / "resolve" / key / f"pr-{int(number)}"


def _names(tree, *args) -> list[str]:
    return [name for name in gitio.git(tree.path, *args, "-z").split("\0") if name]


def _on_base(tree, name) -> bool:
    return gitio.run(tree.path, "cat-file", "-e", f"{tree.base}:{name}").ok


def _take_base(tree, name) -> None:
    if _on_base(tree, name):
        gitio.git(tree.path, "checkout", "-q", tree.base, "--", name)
    else:
        gitio.git(tree.path, "rm", "-q", "-f", "--ignore-unmatch", "--", name)


def prepare(repo, number, head, base, generated) -> Tree:
    """The worktree for one PR, with the base merged in as far as git can do it alone."""
    path = where(repo, number)
    if path.exists():  # left from an earlier run: start clean
        gitio.run(repo, "worktree", "remove", "--force", str(path))
        shutil.rmtree(path, ignore_errors=True)
    gitio.run(repo, "worktree", "prune")
    path.parent.mkdir(parents=True, exist_ok=True)
    gitio.worktree_add(repo, str(path), head)
    tree = Tree(path, head, gitio.head_sha(repo, base), gitio.merge_base(repo, base, head), list(generated))
    merged = gitio.run(path, "merge", "--no-ff", "--no-commit", "-q", tree.base)
    merging = gitio.run(path, "rev-parse", "-q", "--verify", "MERGE_HEAD").ok
    if merged.code not in (0, 1) or (merged.code == 1 and not merging):
        raise gitio.GitError(f"PR #{number}: git could not merge the base in: {(merged.err or merged.out).strip()}")
    if not merging:
        tree.up_to_date = True
    else:
        for name in _names(tree, "diff", "--name-only", "--diff-filter=U"):
            if paths.matches(name, tree.generated, "paths.generated"):
                _take_base(tree, name)  # built output: the base's copy is the right one, no model needed
        tree.conflicts = _names(tree, "diff", "--name-only", "--diff-filter=U")
        tree.was_conflicted = list(tree.conflicts)
        for entry in gitio.git(path, "ls-files", "-s", "-z").split("\0"):
            meta, _, name = entry.partition("\t")
            if name and meta.split()[2] == "0":
                tree.auto[name] = meta.split()[1]
    if not tree.conflicts:
        conclude(tree)
    return tree


def conclude(tree) -> None:
    """Make the merge commit once no conflict is left, then restore the generated files."""
    if tree.merge is None and not tree.up_to_date:
        for name in tree.conflicts:
            target = tree.path / name
            text = target.read_text(encoding="utf-8", errors="replace") if target.is_file() else ""
            if any(MARKER.match(line) for line in text.splitlines()):
                raise gitio.GitError(f"conflict markers are still in {name}")
        gitio.git(tree.path, "add", "-A")
        gitio.git(tree.path, "commit", "-q", "--no-edit")
        tree.merge, tree.conflicts = gitio.head_sha(tree.path), []
    changed = gitio.diff_names(tree.path, tree.fork, tree.head)
    tree.restored = sorted(name for name in changed if paths.matches(name, tree.generated, "paths.generated"))
    for name in tree.restored:
        _take_base(tree, name)
    if tree.restored and gitio.is_dirty(tree.path):
        gitio.git(tree.path, "commit", "-q", "-m", RESTORE)
    tree.gaps = [f"{name} is generated and was put back to the base's version. If the pull request's edit to it "
                 "is not already made in its source, make it there: change its source, never the built file."
                 for name in tree.restored]


def conflict_hunks(tree, context=3, room=30_000) -> str:
    """The conflicted regions of every conflicted file, with a few lines around each."""
    parts = []
    for name in tree.conflicts:
        try:
            lines = (tree.path / name).read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            parts.append(f"### {name}\n(binary, deleted on one side, or unreadable: decide which side's file to keep)")
            continue
        keep, opened = set(), None
        for at, line in enumerate(lines):
            if line.startswith(_OPEN):
                opened = at
            elif line.startswith(_CLOSE) and opened is not None:
                keep.update(range(max(0, opened - context), min(len(lines), at + context + 1)))
                opened = None
        shown, last = [], None
        for at in sorted(keep):
            shown += ["..."] if last is not None and at != last + 1 else []
            shown.append(lines[at])
            last = at
        parts.append(f"### {name}\n" + "\n".join(shown))
    text = "\n\n".join(parts)
    return text if len(text) <= room else text[:room] + "\n[clipped to fit]"


def base_commits(repo, head, base, names, most=20) -> str:
    """The commits on the base, not on the PR, that touched these files: what the PR has to fit in with."""
    if not names:
        return ""
    return gitio.git(repo, "log", f"-n{int(most)}", "--format=%h %s", f"{head}..{base}", "--", *names)
