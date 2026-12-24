"""Test failures that are already on the base, so a change fails only on a failure of its own.

With commands.baseline true, the test command's failures on the base SHA are found once per SHA and kept
in the ledger (the baselines table). commands.failures is the regex that pulls failing test names out
of the output: its first group, or the whole match when it has none.

    judge = baseline.Judge(pattern, lambda: baseline.on_base(args, cfg, slug, repo, base_sha),
                           baseline.rerunner(args, cfg, tree))
    ran = proof.run(args, "test", cfg.commands.test, tree, judge=judge)

The judge is asked only when the test command fails. A failure that is also on the base does not
count. A new one is run again on its own before it counts, so a flaky test does not fail a change.
A command that stops at its first failure (pytest -x, --maxfail, --bail, ...) is never cleared: a failure
already on the base would hide every test after it.
"""
import re
import shlex

from . import CmemError, proof, records

# Flags that stop a test run at its first failure, each as a whole word (an "=value" may follow).
_FAIL_FAST = re.compile(r"(?<![\w-])(-x|--exitfirst|--maxfail|--bail|--fail-fast|-failfast)(?:=\S*)?(?![\w-])")
# pytest's -x among other short flags (-xvs, -vx): only flags that take no value may come before it, so the x
# in -rx (a value of -r) does not count. Only within one pytest command, up to the next ; & | or line.
_PYTEST_X = re.compile(r"\bpy\.?test\b[^;&|\n]*?(?<![\w-])(-[svql]*x[A-Za-z0-9]*)(?![\w-])")


def failfast(command: str) -> str:
    """The first flag in command that stops the run at the first failure, or "" when there is none."""
    hit = _FAIL_FAST.search(command or "")
    if hit:
        return hit[0]
    hit = _PYTEST_X.search(command or "")
    return hit[1] if hit else ""


def printed(output: str, pattern: str) -> list[str]:
    """The failing test names in output, as the runner wrote them: once each, in the order they appear.
    The name is the pattern's first group, or the whole match when it has none. An empty pattern finds none."""
    if not pattern:
        return []
    found, names = re.compile(pattern, re.M), {}
    for hit in found.finditer(output):
        name = (hit[1] if found.groups else hit[0] or "").strip()
        if name:
            names[name] = True
    return list(names)


def _named(output: str, pattern: str) -> dict:
    """Each failing test in output, in the order they appear: the name as the ledger keeps it -> the
    names the test runner printed for it. They differ when a name holds something the ledger never keeps."""
    named = {}
    for name in printed(output, pattern):
        named.setdefault(records.scrub(name), {})[name] = True
    return {kept: list(held) for kept, held in named.items()}


def failures(output: str, pattern: str) -> list[str]:
    """The failing test names in output, once each, in the order they appear, as the ledger keeps them."""
    return list(_named(output, pattern))


def _blocked(what: str, ran) -> CmemError:
    return CmemError(f"the baseline could not be taken: {what}: {ran.why}. Nothing was recorded.")


def on_base(args, cfg, slug: str, repo, sha: str) -> list[str]:
    """The names of the tests that fail on sha: from the ledger, or by running the test command there
    once, in a clean work tree. A run that cannot say which tests failed is blocked (exit 3)."""
    command = cfg.commands.test
    kept = records.get_baseline(slug, sha, command)
    if kept is not None:
        return kept["failures"]
    found = []

    def judge(ran):  # a red base is a fact about the base, not a failed step of this change
        found[:] = failures(ran.output, cfg.commands.failures)
        if found:
            ran.outcome, ran.why = "ok", f"{len(found)} test{'s' * (len(found) > 1)} fail on the base"

    with proof.worktree(repo, sha) as tree:
        if cfg.commands.get("setup"):
            setup = proof.run(args, "baseline:setup", cfg.commands.setup, tree)
            if setup.outcome != "ok":
                raise _blocked(f"the setup command on the base {sha[:12]}", setup)
        ran = proof.run(args, "baseline", command, tree, judge=judge)
    if ran.outcome == "failed":
        raise _blocked(f"the test command failed on the base {sha[:12]} and commands.failures matched no "
                       "test name in its output", ran)
    if ran.outcome != "ok":
        raise _blocked(f"the test command on the base {sha[:12]}", ran)
    records.put_baseline(slug, sha, command, found, ran.seconds)
    return found


class Judge:
    """Decides a failed test run against the baseline. Give it to proof.run as the judge.

    base() returns the names that fail on the base; it is called only when there is something to
    compare. rerun(name) runs one new failure again and says whether it failed again; it is given the
    name as the test runner printed it. What the judge keeps and shows is the name as the ledger keeps it.
    """

    def __init__(self, pattern: str, base, rerun):
        self.pattern, self.base, self.rerun = pattern, base, rerun
        self.new, self.known, self.passed_again, self.failfast = [], [], [], ""

    def __call__(self, ran) -> None:
        self.failfast = failfast(ran.command)
        if self.failfast:  # the run stopped at its first failure: the tests after it never ran
            ran.why += (f", and the baseline cannot clear it: {self.failfast} stops the run at the first failure, "
                        "and the baseline needs the whole suite to run")
            return
        printed = _named(ran.output, self.pattern)
        failing = list(printed)
        if not failing:
            ran.why += ", and commands.failures matched no test name, so no failure can be told from the base's"
            return
        on_base = set(self.base())
        self.known = [name for name in failing if name in on_base]
        fresh = [name for name in failing if name not in on_base]
        self.new = [name for name in fresh if any([self.rerun(one) for one in printed[name]])]  # the runner's own names
        self.passed_again = [name for name in fresh if name not in self.new]
        if self.new:
            ran.why = f"{len(self.new)} new failure{'s' * (len(self.new) > 1)}: {', '.join(self.new[:5])}"
            return
        said = [f"{len(self.known)} failure{'s are' if len(self.known) > 1 else ' is'} also on the base"] * bool(self.known)
        said += [f"{', '.join(self.passed_again[:5])} passed when run again"] * bool(self.passed_again)
        ran.outcome, ran.why = "ok", "; ".join(said)

    def to_dict(self) -> dict:
        return {"new": self.new, "known": self.known, "passed_again": self.passed_again, "failfast": self.failfast}


def rerunner(args, cfg, tree, timeout: float | None = None):
    """rerun(name) -> True when the test fails again. commands.rerun runs one test ("{test}" is its name,
    quoted for the shell). Without it the whole test command runs again, once, for every name asked."""
    single, whole = cfg.commands.get("rerun", ""), {}
    if single and "{test}" not in single:
        raise CmemError('"commands.rerun" must hold {test}, the place for the test name', exit_code=2)

    def rerun(name: str) -> bool:
        if "failed" in whole:
            return whole["failed"](name)
        ran = proof.run(args, "rerun", single.replace("{test}", shlex.quote(name)) or cfg.commands.test, tree, timeout)
        if ran.outcome == "blocked":
            raise CmemError(f"a new failure could not be run again: the command {ran.why}")
        if single:
            return ran.outcome != "ok"
        names = set(failures(ran.output, cfg.commands.failures))  # a failed run that names no test clears nothing
        whole["failed"] = lambda asked: ran.outcome != "ok" and (not names or records.scrub(asked) in names)
        return whole["failed"](name)
    return rerun
