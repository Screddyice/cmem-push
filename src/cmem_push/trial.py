"""The trial merge: when the base moved since a PR's checks ran, the typecheck and the tests run on
what the merge would leave, in a clean work tree, before the PR is sent to GitHub to be merged.

With stage.test_parts above 1 the test command runs in that many parts at once, each in its own work
tree of the same files. The FAILED lines of every part are read together, so a failure in one part
cannot hide a new failure in another, and the comparison with the base is the same as for one run."""
import contextlib
import re
import shlex
import shutil
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

from . import baseline, gitio, landing, proc, progress, records

BLOCKED = "could not be checked on a trial merge"
TIMEOUT = 1800  # seconds one command may take: a hung test is a check that did not run


@contextlib.contextmanager
def worktree(repo, commit):
    path = tempfile.mkdtemp(prefix="cmem-push-trial-")
    try:
        gitio.worktree_add(repo, path, commit)
        yield path
    finally:
        with contextlib.suppress(gitio.GitError):
            gitio.worktree_remove(repo, path)
        shutil.rmtree(path, ignore_errors=True)


def failing(output: str, pattern: str) -> list[str]:
    """The failing test names commands.failures finds: its first group, or the whole match without one."""
    found = re.compile(pattern, re.M)
    names = (hit[1] if found.groups else hit[0] for hit in found.finditer(output))
    return list(dict.fromkeys(records.scrub(name.strip()) for name in names if name and name.strip()))


def could_not(name: str, ran) -> str:
    """Why a command's run says nothing about the code, or "" when it ran."""
    if ran.timed_out:
        return f"the {name} command timed out after {TIMEOUT}s"
    said = (ran.err.strip().splitlines() or [""])[-1]
    return f"the {name} command was not found" + (f" ({said})" if said else "") if ran.missing else ""


def _parts(cfg) -> int:
    return int(cfg.stage.get("test_parts", 1) or 1)


def _joined(chunks) -> str:
    return "".join(chunk if not chunk or chunk.endswith("\n") else chunk + "\n" for chunk in chunks)


def _combine(runs: list) -> proc.Result:
    """One Result for every part: timed out or missing if any part was, failed if any part failed."""
    out, err = _joined(run.out for run in runs), _joined(run.err for run in runs)
    hung = next((run for run in runs if run.timed_out), None)
    if hung:
        return proc.Result(124, out, err, timed_out=True)
    missing = next((run for run in runs if run.missing), None)
    if missing:
        return proc.Result(missing.code, out, err, missing=True)
    failed = next((run for run in runs if not run.ok), None)
    return proc.Result(failed.code if failed else 0, out, err)


def _split_files(work, cfg, k: int, n: int):
    """The files of part k of n, or a BLOCKED reason."""
    command = cfg.commands.test_split.replace("{part}", str(k)).replace("{parts}", str(n))
    ran = proc.run(command, cwd=work, timeout=TIMEOUT)
    why = could_not("test_split", ran)
    if why:
        return [], f"{BLOCKED}: {why}"
    if not ran.ok:
        said = ((ran.err or ran.out).strip().splitlines() or [f"exit {ran.code}"])[-1]
        return [], f"{BLOCKED}: the test split for part {k} of {n} failed ({said})"
    names = ran.out.split()
    if not names:
        return [], f"{BLOCKED}: the test split for part {k} of {n} named no files"
    return names, ""


def _frozen(repo, work) -> str:
    """A commit of the files now in work, so each part can have its own work tree of them."""
    tree = gitio.git(work, "write-tree")
    head = gitio.git(work, "rev-parse", "HEAD")
    made = proc.run(["git", "-c", "user.name=cmem-push", "-c", "user.email=cmem-push@invalid",
                     "commit-tree", tree, "-p", head, "-m", "trial merge"], cwd=repo)
    if not made.ok:
        raise gitio.GitError("git not found" if made.missing else f"git commit-tree failed: {made.err.strip()}")
    return made.out.strip()


@contextlib.contextmanager
def _part_trees(repo, work, n: int):
    commit, paths = _frozen(repo, work), []
    try:
        for _ in range(n):
            path = tempfile.mkdtemp(prefix="cmem-push-trial-")
            gitio.worktree_add(repo, path, commit)
            paths.append(path)
        yield paths
    finally:
        for path in paths:
            with contextlib.suppress(gitio.GitError):
                gitio.worktree_remove(repo, path)
            shutil.rmtree(path, ignore_errors=True)


def run_tests(repo, cfg, work, command: str):
    """Run the test command on the files in work. Returns (Result, "") or (None, blocked reason).

    stage.test_parts of 1 is one run of the whole command. Above 1, commands.test_split names the
    files of each part and the parts run at the same time, each in its own work tree."""
    n = _parts(cfg)
    if n <= 1:
        return proc.run(command, cwd=work, timeout=TIMEOUT), ""
    files, blocked = [], ""
    for k in range(1, n + 1):
        names, blocked = _split_files(work, cfg, k, n)
        if blocked:
            return None, blocked
        files.append(names)
    progress.say(f"running the test command in {n} parts")
    runs = [None] * n

    def one(index, trees):
        quoted = " ".join(shlex.quote(name) for name in files[index])
        runs[index] = proc.run(f"{command} {quoted}", cwd=trees[index], timeout=TIMEOUT)

    with _part_trees(repo, work, n) as trees:
        pool = ThreadPoolExecutor(n, thread_name_prefix="cmem-push-trial")
        try:
            for future in [pool.submit(one, index, trees) for index in range(n)]:
                future.result()
        except BaseException:
            proc.halt()
            try:
                pool.shutdown(wait=True, cancel_futures=True)
            finally:
                proc.resume()
            raise
        pool.shutdown(wait=True)
    if any(run is None for run in runs):
        return None, f"{BLOCKED}: a test part did not run"
    return _combine(runs), ""


def on_base(repo, slug, cfg, tip: str):
    """The tests that already fail on the base tip: from the ledger, or run there once and kept.
    None when that run could not say (it could not run, or failed without naming a test)."""
    command = cfg.commands.test
    kept = records.get_baseline(slug, tip, command)
    if kept is not None:
        return kept["failures"]
    started = time.monotonic()
    with worktree(repo, tip) as tree:
        progress.say("running the test command on the base, to see what fails there already")
        ran, blocked = run_tests(repo, cfg, tree, command)
    if blocked or ran is None:
        return None
    names = [] if ran.ok else failing(ran.out + ran.err, cfg.commands.failures)
    if could_not("test", ran) or (not ran.ok and not names):
        return None
    records.put_baseline(slug, tip, command, names, round(time.monotonic() - started, 3))
    return names


def check(repo, slug, cfg, facts: dict, base: str) -> list[str]:
    """Why this head may not be merged into the base as it is now; empty when it may.

    Nothing is run when the head already holds the base tip, or when the merge leaves exactly the
    head's own files: the checks on the head saw that. A reason that starts with BLOCKED means a
    command could not run, which is never a pass.
    """
    commands = [(name, cfg.commands[name]) for name in ("typecheck", "test") if cfg.commands[name].strip()]
    if not commands:
        return []
    moved = landing.fetch_head(repo, facts)
    if moved:
        return [moved]
    gitio.fetch(repo, "origin", f"+refs/heads/{base}:refs/remotes/origin/{base}")
    head, tip = facts["sha"], gitio.head_sha(repo, f"origin/{base}")
    if gitio.is_ancestor(repo, tip, head):
        return []
    tried = gitio.run(repo, "merge-tree", "--write-tree", tip, head)
    if tried.code == 1:
        return [f"conflicts with {base}: left for resolve"]
    if not tried.ok:
        raise gitio.GitError("git not found" if tried.missing else f"git merge-tree failed: {tried.err.strip()}")
    tree = tried.out.split()[0]
    if tree == gitio.git(repo, "rev-parse", f"{head}^{{tree}}"):
        return []
    with worktree(repo, tip) as work:
        gitio.git(work, "read-tree", "-u", "--reset", tree)  # the merged files, with no commit made
        for name, command in commands:
            progress.say(f"running the {name} command on the merged files")
            if name == "test":
                ran, blocked = run_tests(repo, cfg, work, command)
                if blocked:
                    return [blocked]
            else:
                ran = proc.run(command, cwd=work, timeout=TIMEOUT)
            if could_not(name, ran):
                return [f"{BLOCKED}: {could_not(name, ran)}"]
            if ran.ok:
                continue
            detail = ((ran.out + ran.err).strip().splitlines() or [f"exit {ran.code}"])[-1].strip()
            stops = baseline.failfast(command) if name == "test" and cfg.commands.baseline else ""
            if stops:  # the run stopped at its first failure: the tests after it never ran
                detail += (f"; the baseline cannot clear it: {stops} stops the run at the first failure, "
                           "and the baseline needs the whole suite to run")
            elif name == "test" and cfg.commands.baseline:
                known = on_base(repo, slug, cfg, tip)
                if known is None:
                    return [f"{BLOCKED}: the tests that already fail on {base} ({tip[:8]}) could not be told"]
                names = failing(ran.out + ran.err, cfg.commands.failures)
                new = [test for test in names if test not in set(known)]
                if names and not new:
                    continue  # every failure is already on the base
                detail = ", ".join(new[:5]) + (f" and {len(new) - 5} more" if len(new) > 5 else "") if new else detail
            return [f"{name} fails on a trial merge with {base} ({tip[:8]}): {detail}"]
    return []
