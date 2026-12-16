"""Already there? Whether a PR's changes are on the base branch, and how much two open PRs share.

    ref = triage_landed.fetch_head(repo, number, head_sha)       # refs/cmem-push/pr/<n>, never checked out
    found = triage_landed.already_there(repo, number, ref, "origin/main")
    found.there, found.how, found.commit, found.applied, found.total, found.left, found.detail

The checks run in the contract's order and stop at the first that holds: the patch-id of the PR's
whole diff equals a base commit's (a squash merge), base commits whose subject ends in (#n) change
every file the PR changes, the head is an ancestor of the base, git cherry shows every commit
applied, or merging the head into the base in memory gives the base's own tree. Nothing from the PR is checked out or run.
"""
import hashlib
import json
import os
import re
from dataclasses import dataclass, field

from . import config, gitio, paths, proc

REF = "refs/cmem-push/pr/{}"
_SHA = re.compile(r"[0-9a-f]{40}([0-9a-f]{24})?")
_NUMBER = re.compile(r"\(#(\d+)\)$")
# Patch-ids must not change with the person's diff settings.
_PIN = "git -c diff.noprefix=false -c diff.mnemonicPrefix=false -c core.quotePath=true"
_PATCH = f"{_PIN} diff-tree -p -r --no-ext-diff --no-textconv"


@dataclass(frozen=True)
class Landed:
    there: bool                 # every change of the PR is already on the base
    how: str = ""               # patch-id, subject, ancestor, cherry or merge-tree; "" when not there
    commit: str | None = None   # the base commit that carried the change, when one can be named
    carrier_pr: int | None = None  # the PR number in that commit's subject, if it has one
    applied: int = 0            # the PR's commits git cherry finds on the base
    total: int = 0              # the PR's commits
    left: list = field(default_factory=list)  # subjects of the commits not on the base
    detail: str = ""            # one line for the report


def _sha(repo, ref) -> str:
    found = gitio.head_sha(repo, ref)
    if not _SHA.fullmatch(found):
        raise gitio.GitError(f"git gave {found!r} for {ref}, not a commit id")
    return found


def fetch_head(repo, number, sha, remote="origin") -> str:
    """Fetch the PR head GitHub named, by SHA, to refs/cmem-push/pr/<n>. Never FETCH_HEAD, never a checkout."""
    number, sha = int(number), str(sha)
    if not _SHA.fullmatch(sha):
        raise gitio.GitError(f"PR #{number}: {sha!r} is not a full commit id")
    ref = REF.format(number)
    for source in (sha, f"refs/pull/{number}/head"):  # a host that refuses a bare SHA still serves the PR ref
        asked = gitio.run(repo, "fetch", "-q", "--no-tags", remote, f"+{source}:{ref}")
        if asked.ok and gitio.run(repo, "rev-parse", "--verify", "-q", f"{ref}^{{commit}}").out.strip() == sha:
            return ref
    gitio.run(repo, "update-ref", "-d", ref)  # never leave the name on a commit GitHub did not name
    raise gitio.GitError(f"PR #{number}: its head {sha[:12]} could not be fetched from {remote}: "
                         f"{asked.err.strip() or 'the PR ref points at another commit'}")


class PatchIds:
    """commit -> patch-id for base commits, kept on disk: a commit's patch-id never changes."""

    def __init__(self, repo):
        self.repo, self.path, self.known = repo, config.home() / config.channel() / "patch-ids.json", None

    def _load(self) -> dict:
        if self.known is None:
            try:
                kept = json.loads(self.path.read_text(encoding="utf-8"))
                self.known = kept if isinstance(kept, dict) else {}
            except (OSError, ValueError):  # no cache yet, or a damaged one: it is rebuilt, never trusted
                self.known = {}
        return self.known

    def between(self, since, base) -> dict:
        """commit -> patch-id for the non-merge commits in since..base (a commit that changes nothing has "")."""
        known = self._load()
        commits = gitio.git(self.repo, "rev-list", "--no-merges", f"{since}..{base}").split()
        missing = [commit for commit in commits if commit not in known]
        if missing:
            done = proc.run(f"{_PATCH} --stdin | git patch-id --stable", cwd=self.repo, input="\n".join(missing) + "\n")
            if not done.ok:
                raise gitio.GitError(f"cannot compute patch-ids on the base: {done.err.strip()}")
            found = dict(reversed(line.split()) for line in done.out.splitlines() if len(line.split()) == 2)
            known.update({commit: found.get(commit, "") for commit in missing})
            self.path.parent.mkdir(parents=True, exist_ok=True)
            scratch = self.path.with_suffix(f".{os.getpid()}.tmp")
            scratch.write_text(json.dumps(known), encoding="utf-8")
            os.replace(scratch, self.path)
        return {commit: known[commit] for commit in commits}


def _subject(repo, commit) -> str:
    return gitio.git(repo, "log", "-1", "--format=%s", commit)


def _cited(repo, how, commit) -> Landed:
    subject = _subject(repo, commit)
    carrier = _NUMBER.search(subject)
    return Landed(True, how, commit, int(carrier[1]) if carrier else None,
                  detail=f"already on the base: commit {commit[:7]} ({subject}) carries it ({how})")


def _newest(repo, *log_args) -> int:
    """The newest commit time (when it was committed, in seconds) among the commits log_args names, 0 for none."""
    return max(map(int, gitio.git(repo, "log", "--format=%ct", *log_args).split()), default=0)


def already_there(repo, number, head_ref, base_ref, patch_ids=None) -> Landed:
    """Whether the PR's changes are on base_ref already, with the commit that carried them when known."""
    head, base = _sha(repo, head_ref), _sha(repo, base_ref)
    fork = gitio.merge_base(repo, base, head)
    whole = proc.run(f"{_PATCH} {fork} {head} | git patch-id --stable", cwd=repo)
    if not whole.ok:
        raise gitio.GitError(f"PR #{number}: cannot compute the patch-id of its diff: {whole.err.strip()}")
    mine = whole.out.split()[0] if whole.out.strip() else ""
    on_base = (patch_ids or PatchIds(repo)).between(fork, base)
    for commit, patch in on_base.items():
        if mine and patch == mine:
            return _cited(repo, "patch-id", commit)
    named, touched = [], set()  # base commits whose subject names this PR, and the files they change
    for line in gitio.git(repo, "log", "--format=%H %s", f"{fork}..{base}").splitlines():
        commit, _, subject = line.partition(" ")
        found = _NUMBER.search(subject)
        if found and int(found[1]) == int(number):
            named.append(commit)
            touched.update(gitio.diff_names(repo, f"{commit}^", commit))
    missed = sorted(set(gitio.diff_names(repo, fork, head)) - touched)
    # a subject alone is not evidence: the named commits must change every file of the PR, and be at least as new
    # as its newest commit, because a commit cannot have carried work that was done after it
    late = bool(named) and _newest(repo, f"{fork}..{head}") > max(_newest(repo, "-1", commit) for commit in named)
    if named and not missed and not late:
        return _cited(repo, "subject", named[0])
    if gitio.is_ancestor(repo, head, base):
        return Landed(True, "ancestor", detail=f"already on the base: its head {head[:7]} is part of the base")
    marks = [line.split() for line in gitio.git(repo, "cherry", base, head).splitlines() if line.strip()]
    left = [_subject(repo, commit) for mark, commit in marks if mark == "+"]
    applied, total = len(marks) - len(left), len(marks)
    if total and not left:
        return Landed(True, "cherry", applied=applied, total=total,
                      detail=f"already on the base: each of its {total} commits has an equal commit there")
    merged = gitio.run(repo, "merge-tree", "--write-tree", base, head)
    if merged.code not in (0, 1):  # 1 is a conflict, which is an answer; anything else is git failing
        raise gitio.GitError(f"PR #{number}: cannot merge it in memory: {merged.err.strip()}")
    if merged.ok and merged.out.split()[:1] == [gitio.git(repo, "rev-parse", f"{base}^{{tree}}")]:
        return Landed(True, "merge-tree", applied=applied, total=total,
                      detail="already on the base: merging it in changes nothing")
    detail = "not on the base"
    if applied:
        detail = f"{applied} of {total} commits are on the base already; left: " + "; ".join(left)
    if named and missed:
        detail += (f"; commit {named[0][:7]} names #{int(number)} in its subject but the PR's changes to "
                   + ", ".join(missed) + " are not in it")
    elif named:
        detail += (f"; commit {named[0][:7]} names #{int(number)} in its subject, but the PR has commits made "
                   "after it")
    return Landed(False, applied=applied, total=total, left=left, detail=detail)


def hunks(repo, since, head) -> set:
    """The PR's hunks as (path, digest of its added and removed lines), for comparing two PRs."""
    found = set()
    for file in paths.split_diff(paths.diff(repo, since, head)):
        for hunk in file.hunks:
            lines = [line[:1] + line[1:].strip() for line in hunk.split("\n")[1:] if line[:1] in ("+", "-")]
            digest = hashlib.sha1("\n".join(lines).encode("utf-8", "surrogateescape")).hexdigest()
            found.add((file.path, digest))
    return found


def overlap(mine: set, theirs: set) -> dict:
    """How many hunks two PRs share, out of the smaller one's count. Shared files alone count for nothing."""
    return {"shared": len(mine & theirs), "of": min(len(mine), len(theirs))}
