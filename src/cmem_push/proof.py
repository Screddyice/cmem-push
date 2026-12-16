"""The testing environment for `pr`: a clean work tree of one commit, and the repo's commands run in it.

    with proof.worktree(repo, sha) as tree:
        ran = proof.run_all(args, cfg, tree)        # setup, lint, typecheck, test, e2e
    if not proof.passed(ran): ...

The work tree holds the commit and nothing else, so a file that was never committed cannot make a test
pass. Each command is one timed step (steps.py). A command that exits non-zero has failed; one that ran
out of time or could not start is blocked, because a check that did not run is never a pass.

    found = proof.red_first(args, cfg, repo, merge_base, head, changed_names)

is the red-first proof: the tests a change touches must fail on the code the change started from.
"""
import contextlib
import re
import shlex
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from . import CmemError, config, gitio, paths, proc, steps

TIMEOUT = 3600  # seconds for one command
ORDER = ("setup", "lint", "typecheck", "test", "e2e")  # setup is optional: it prepares the clean work tree


@contextlib.contextmanager
def worktree(repo, sha):
    """A clean, detached work tree of sha under CMEM_PUSH_HOME/worktrees. It is removed afterwards."""
    home = config.home() / "worktrees"
    home.mkdir(parents=True, exist_ok=True)
    tree = Path(tempfile.mkdtemp(prefix=f"{str(sha)[:12]}-", dir=home)).resolve()
    try:
        gitio.worktree_add(repo, tree, sha)
        yield tree
    finally:
        shutil.rmtree(tree, ignore_errors=True)
        gitio.run(repo, "worktree", "prune")  # git forgets a work tree whose folder is gone


@dataclass
class Ran:
    """One command and how it ended. outcome is ok, failed, blocked or skipped."""
    name: str
    command: str
    outcome: str
    code: int | None = None  # None when it did not run
    seconds: float = 0.0
    output: str = ""  # stdout, then stderr, as the command wrote them
    why: str = ""

    def tail(self, lines: int = 30, chars: int = 3000) -> str:
        """The end of the output: what a person reads to see how the run went."""
        return "\n".join(self.output.rstrip().splitlines()[-lines:])[-chars:]

    def to_dict(self) -> dict:
        return {"name": self.name, "command": self.command, "outcome": self.outcome, "code": self.code,
                "seconds": self.seconds, "why": self.why, "output": self.tail()}


def run(args, name: str, command: str, cwd, timeout: float | None = None, judge=None, passed=None) -> Ran:
    """Run one command line in cwd as the step `name`.

    judge(ran) is called when the command failed and may change ran.outcome and ran.why before the
    step is closed: the baseline uses it to clear a failure that is also on the base. passed(ran) is
    the same for a command that exited 0: the red-first proof uses it, because there a pass is the failure.
    """
    at = len(args.detail.get("steps", []))
    limit = TIMEOUT if timeout is None else timeout
    with steps.step(args, name) as step:
        result = proc.run(command, cwd=str(cwd), timeout=limit)
        ran = Ran(name, command, "ok", result.code, 0.0, result.out + result.err)
        if result.timed_out:
            ran.outcome, ran.why = "blocked", f"timed out after {limit:g}s"
        elif result.missing or result.code == 126:
            said = result.err.strip().splitlines()
            ran.outcome, ran.why = "blocked", "could not start: " + (said[-1] if said else f"exit {result.code}")
        elif result.code != 0:
            ran.outcome, ran.why = "failed", f"exit {result.code}"
            if judge:
                judge(ran)
        elif passed:
            passed(ran)
        {"failed": step.fail, "blocked": step.block}.get(ran.outcome, lambda why: None)(ran.why)
    entry = args.detail["steps"][at]
    ran.seconds = entry["seconds"]
    if ran.why:
        entry["why"] = ran.why
    return ran


def run_all(args, cfg, cwd, judges=None, timeout: float | None = None, only=ORDER, label: str = "") -> list[Ran]:
    """Run the configured commands in order and stop at the first that does not pass.

    A command that is not set is recorded as skipped, and so is everything after a failure. judges maps
    a command name to the judge run() gives it. only names the commands to run; label goes in front of
    each step's name, to tell the runs of one command apart.
    """
    ran, stopped = [], ""
    for name in (name for name in ORDER if name in only):
        command = cfg.commands.get(name, "")
        if not command and name == "setup":
            continue
        why = f"no {name} command is set" if not command else f"{stopped} did not pass" if stopped else ""
        if why:
            steps.skip(args, label + name, why)
            ran.append(Ran(name, command, "skipped", why=why))
            continue
        ran.append(run(args, label + name, command, cwd, timeout, (judges or {}).get(name)))
        ran[-1].name = name
        stopped = "" if ran[-1].outcome == "ok" else name
    return ran


def passed(ran: list[Ran]) -> bool:
    """Every command that is set ran and passed. A command skipped because an earlier one failed is no pass."""
    return all(one.outcome == "ok" or (one.outcome == "skipped" and not one.command) for one in ran)


_TEST_FOLDERS = frozenset({"test", "tests", "__tests__", "spec", "specs", "e2e", "testdata"})
_TEST_NAME = re.compile(r"^(?:test_.*|.*[._-](?:test|spec)\.\w+|.*(?:Test|Tests|Spec)\.\w+|conftest\.py)$")
_NOT_CODE = frozenset({".md", ".mdx", ".rst", ".adoc", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp",
                       ".ico", ".pdf"})
_NOT_CODE_NAMES = frozenset({"license", "licence", "notice", "authors", "changelog", "codeowners", ".gitignore",
                             ".gitattributes"})


def kinds(names, generated=()) -> dict:
    """Sort changed paths into tests, production and other.

    A test is a file in a test folder or with a test name. Other is what no test can prove: built
    output, lockfiles, documents and images. Everything else is production code, settings and workflow
    files included, because a change to them changes what runs.
    """
    found = {"tests": [], "production": [], "other": []}
    for name in names:
        path = PurePosixPath(name)
        if paths.matches(name, generated, "paths.generated") or path.name in paths.LOCKFILES:
            kind = "other"
        elif _TEST_FOLDERS.intersection(path.parts[:-1]) or _TEST_NAME.match(path.name):
            kind = "tests"
        elif path.suffix.lower() in _NOT_CODE or path.name.lower() in _NOT_CODE_NAMES:
            kind = "other"
        else:
            kind = "production"
        found[kind].append(name)
    return found


@dataclass
class Proof:
    """How the red-first proof ended: proved, not_red, no_tests, waived, not_needed or blocked."""
    status: str
    why: str = ""
    tests: list = field(default_factory=list)  # the changed test files that were run on the base code
    failures: list = field(default_factory=list)  # the failing tests that are not on the base, when names are known
    ran: Ran | None = None

    @property
    def ok(self) -> bool:
        return self.status in ("proved", "waived", "not_needed")

    def to_dict(self) -> dict:
        ran = self.ran.to_dict() if self.ran else {}
        return {"status": self.status, "why": self.why, "tests": self.tests, "failures": self.failures,
                "command": ran.get("command", ""), "output": ran.get("output", "")}


def _overlay(repo, tree, head: str, tests: list) -> list:
    """Put head's version of each changed test file into the work tree of the base code. Returns the
    ones head still has."""
    listed = gitio.git(repo, "--literal-pathspecs", "ls-tree", "-r", "-z", "--name-only", head, "--", *tests)
    there = [name for name in listed.split("\0") if name]
    for name in set(tests) - set(there):  # a test the change deletes is not run against the base code
        (tree / name).unlink(missing_ok=True)
    if there:
        gitio.git(tree, "--literal-pathspecs", "checkout", "--quiet", head, "--", *there)
    return there


def _generated(cfg) -> list[str]:
    return [entry if isinstance(entry, str) else entry["glob"] for entry in cfg.paths.generated]


def _runnable(names) -> list:
    return [name for name in names if _TEST_NAME.match(PurePosixPath(name).name) and not name.endswith("conftest.py")]


def _command(cfg, tests: list) -> str:
    """The command the proof runs: commands.proof with the test files in it, else the whole test command.

    Only files named like a test go into commands.proof. A fixture, a conftest.py or a test the change
    deletes would make it fail for a reason that proves nothing; with none left, the whole suite runs.
    """
    single = cfg.commands.get("proof", "")
    if single and "{files}" not in single:
        raise CmemError('"commands.proof" must hold {files}, the place for the changed test files', exit_code=2)
    runnable = _runnable(tests)
    return single.replace("{files}", " ".join(shlex.quote(name) for name in runnable)) if single and runnable else cfg.commands.test


def before(cfg, names, reason: str = "") -> Proof | None:
    """What can be said about the proof without running anything, or None when the tests have to be run.

    `pr` asks this first, so a change with no test at all is turned back before the suite runs.
    """
    found = kinds(names, _generated(cfg))
    tests = found["tests"]
    if not found["production"]:
        return Proof("not_needed", "only tests changed" if tests else "no production code changed", tests)
    if reason:
        return Proof("waived", reason, tests)
    if not tests:
        return Proof("no_tests", "production code changed and no test did. Add a test that fails without the "
                     "change, or say why none is needed with --no-tests-reason.")
    if not _command(cfg, tests):
        return Proof("blocked", "tests changed and no test command is set (commands.test), so nothing can "
                     "show that they fail on the base code", tests)
    return None


def _alike(tests: list, older: list) -> list:
    """The test files that show commands.proof works on the base code: the changed ones the base has and,
    for each kind of file (its suffix) without one, the nearest older test. Empty when a kind has none."""
    chosen = [name for name in tests if name in older]
    for name in tests:
        kind, folders = PurePosixPath(name).suffix, PurePosixPath(name).parents
        if kind not in [PurePosixPath(one).suffix for one in chosen]:
            same = [one for one in older if PurePosixPath(one).suffix == kind]
            if not same:
                return []
            chosen.append(max(same, key=lambda one: len(set(folders) & set(PurePosixPath(one).parents))))
    return chosen


def _settle(now: list, fresh: list, old: list, base: str, stops: str, pattern: str) -> tuple[str, str, list]:
    """What a red run of the changed tests on the base code shows: (status, why, the failures that count).

    now names the tests that failed in it, and fresh those of them in a test file the change adds. old names
    the tests that fail on the base without the change's tests, and base is how the same run ends there:
    "green", "idle" (green, but there was no test to run), "red" or "unknown". stops is the flag that ends a
    run at its first failure, which leaves old incomplete.

    A non-zero exit alone is no evidence: the runner may have stopped before any test. What counts is a
    failure with a name that is not an old one or, when nothing is named, a run that is green on an older test
    and red only with the changed files. The second also covers a test that cannot be loaded on the base.
    """
    told = base in ("green", "idle") or bool(old and not stops)  # every old failure is known by its name
    new = [name for name in now if name not in old]
    count = new if told else fresh
    if count:
        return "proved", "the changed tests failed on the base code, as they should", count
    if now and told:
        return "not_red", ("the changed tests add no failure on the base code: every test that fails there already "
                           "failed before the change"), []
    if not now and base == "green":
        return "proved", ("the changed tests failed on the base code or could not be loaded there, as they should: "
                          "the same run passes without them"), []
    if now:
        why = (f"the test command stops at its first failure ({stops}), so an old failure may have hidden others, and "
               "nothing" if old else "the run on the base code fails without the changed tests too and names no test "
               "there, so nothing" if base == "red" else "the base has no other test to try the same run on, so nothing")
        return "blocked", (f"{why} shows that the failures are new: {', '.join((new or now)[:5])}. A failure counts then "
                           "only when its name starts with a test file the change adds. Make the base pass, or use "
                           "--no-tests-reason"), []
    why = ("it fails without the changed tests too" if base == "red" else
           "the base has no other test to show that the runner works there")
    how = ("Make the base pass, let commands.failures also name a test file that cannot be loaded," if pattern else
           "Set commands.failures to a pattern that names failing tests,")
    return "blocked", (f"the run on the base code failed{' and named no test' if pattern else ''}, and {why}, so nothing "
                       f"shows that a changed test failed there. {how} or use --no-tests-reason"), []


def red_first(args, cfg, repo, base: str, head: str, names, reason: str = "", known=None) -> Proof:
    """The base half of the red-first proof: the tests the change touches, run on the base code, must fail.

    names are the paths the change touches. reason is --no-tests-reason: it waives the proof and is kept.
    known() returns the test names that already fail on the base (the baseline); with commands.failures
    set, a failure only counts when it is not one of them. The other half, that the same tests pass on the
    branch, is the branch's own test run.

    The run is commands.proof when set, with "{files}" standing for the changed test files, each quoted
    for the shell. Without it the whole test command runs.

    A red run alone does not show that a changed test failed: the base may be red without them, or the runner
    may not work there. When no failure is named in a test file the change adds and known() does not settle it,
    the run is made once more without the change's tests: the whole test command or, with commands.proof, an
    older test of the same kind. _settle() says what the two runs show together.
    """
    settled = before(cfg, names, reason)
    if settled:
        return settled
    tests = kinds(names, _generated(cfg))["tests"]
    from . import baseline  # baseline imports this module
    proof = Proof("proved", tests=tests)
    pattern = cfg.commands.failures

    def named(ran) -> list:
        return baseline.failures(ran.output, pattern) if pattern else []

    def red_before(ran) -> None:  # a red base is a fact about the base, not a failed step of this change
        ran.outcome, ran.why = "ok", "the base code fails without the changed tests too"

    def fresh(failures: list) -> list:
        """The failures whose name starts with a test file the change adds. A moved or edited file may hold old tests."""
        added = gitio.git(repo, "diff", "-M", "--diff-filter=A", "--name-only", "-z", base, head).split("\0")
        files = "|".join(re.escape(name) for name in there if name in added)
        return [one for one in failures if files and re.match(rf"(?:\./)?(?:{files})(?:[:\s]|$)", one)]

    def without() -> tuple[Ran | None, bool]:
        """The same run without the change's tests, and whether the base has an older test for it. No run when
        commands.proof has no older test to take."""
        held = gitio.git(repo, "ls-tree", "-r", "-z", "--name-only", base).split("\0")
        gone = set(tests) - set(there)  # deleted by the change, so not in the first run either
        older = [name for name in kinds(held, _generated(cfg))["tests"] if name not in gone]
        older = _runnable(older) if _runnable(there) else older  # a helper is no test, where tests have a test's name
        again = cfg.commands.test
        if command != again:
            alike = _alike(_runnable(there), older)
            if not alike:
                return None, False
            again = _command(cfg, alike)
        with worktree(repo, base) as tree:
            for name in gone:
                (tree / name).unlink(missing_ok=True)
            if cfg.commands.get("setup"):
                setup = run(args, "red-first:without:setup", cfg.commands.setup, tree)
                if setup.outcome != "ok":
                    return setup, bool(older)
            return run(args, "red-first:without", again, tree, judge=red_before), bool(older)

    def failed(ran) -> None:
        now = named(ran)
        mine, old, ended, stops = fresh(now), [], "unknown", ""
        if now and known:
            old, stops = known(), baseline.failfast(cfg.commands.test)
            ended = "red" if old else "green"
        elif not mine:
            plain, older = without()
            if plain and plain.outcome != "ok":
                proof.status, ran.outcome = "blocked", "blocked"
                ran.why = proof.why = f"the run on the base code without the changed tests did not finish: {plain.why}"
                return
            if plain:
                old, stops = named(plain), baseline.failfast(plain.command)
                ended = "red" if plain.code else "green" if older else "idle"
        proof.status, proof.why, proof.failures = _settle(now, mine, old, ended, stops, pattern)
        ran.why, ran.outcome = proof.why, {"proved": "ok", "blocked": "blocked"}.get(proof.status, ran.outcome)

    def passed(ran) -> None:
        proof.status, ran.outcome = "not_red", "failed"
        ran.why = proof.why = ("the changed tests pass on the base code, so they do not show that the change "
                               "does anything. Add a test that fails without it, or use --no-tests-reason.")

    with worktree(repo, base) as tree:
        there = _overlay(repo, tree, gitio.head_sha(repo, head), tests)  # a name such as HEAD is another commit in there
        command = _command(cfg, there)
        if cfg.commands.get("setup"):
            setup = run(args, "red-first:setup", cfg.commands.setup, tree)
            if setup.outcome != "ok":
                return Proof("blocked", f"the setup command did not pass on the base code: {setup.why}", tests, ran=setup)
        proof.ran = run(args, "red-first", command, tree, judge=failed, passed=passed)
    if proof.ran.outcome == "blocked" and proof.status == "proved":
        proof.status, proof.why = "blocked", f"the run on the base code did not finish: {proof.ran.why}"
    return proof
