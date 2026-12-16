"""Time a command's steps into args.detail["steps"], the list the ledger keeps with every run.

    with steps.step(args, "lint"):
        run_lint()                           # ok when the block ends cleanly
    with steps.step(args, "test") as test:
        if failures:
            test.fail("2 tests failed")      # failed, without raising
    steps.skip(args, "e2e", "no e2e command is set")

Each entry is {"name", "seconds", "outcome"}, and "why" when a reason was given. An error inside the
block marks the step and goes on to the caller: blocked for a CmemError with exit code 3 and for a
crash or Ctrl-C (the CLI ends both with exit 3), failed for any other CmemError. Steps are listed in
the order they started, so a step that holds other steps comes before them and its seconds include theirs.
Each step also says on stderr when it starts and how it ended (progress.say), without the reason.
"""
import contextlib
import time

from . import CmemError, progress

OUTCOMES = ("ok", "failed", "blocked", "skipped")
_clock = time.monotonic


class Step:
    """The step being timed. fail, block and skip set its outcome without raising."""

    def __init__(self, entry: dict):
        self._entry = entry

    @property
    def outcome(self) -> str:
        return self._entry["outcome"]

    @property
    def seconds(self) -> float:
        return self._entry["seconds"]

    def fail(self, why="") -> None:
        _mark(self._entry, "failed", why)

    def block(self, why="") -> None:
        _mark(self._entry, "blocked", why)

    def skip(self, why="") -> None:
        _mark(self._entry, "skipped", why)


def _mark(entry: dict, outcome: str, why="") -> None:
    entry["outcome"] = outcome
    entry.pop("why", None)
    if why:
        entry["why"] = str(why)


def _new(args, name) -> dict:
    if not isinstance(name, str) or not name.strip():
        raise ValueError("a step needs a name")
    if getattr(args, "detail", None) is None:
        args.detail = {}
    entry = {"name": name, "seconds": 0.0, "outcome": "ok"}
    args.detail.setdefault("steps", []).append(entry)
    return entry


@contextlib.contextmanager
def step(args, name):
    """Time the block as one step of the command."""
    entry = _new(args, name)
    progress.say(f"step {name}")
    started = _clock()
    try:
        yield Step(entry)
    except CmemError as exc:
        _mark(entry, "blocked" if exc.exit_code == 3 else "failed")
        raise
    except BaseException:  # a crash or Ctrl-C: the check did not run to its end, which is never a pass
        _mark(entry, "blocked")
        raise
    finally:
        entry["seconds"] = round(_clock() - started, 3)
        progress.say(f"step {name}: {entry['outcome']} in {entry['seconds']:.1f}s")  # never the why: it can hold output


def skip(args, name, why) -> None:
    """Record a step that did not run, and why."""
    _mark(_new(args, name), "skipped", why)
    progress.say(f"step {name}: skipped")


def render(args) -> str:
    """One line per step for the command's text output: name, seconds, outcome and the reason if any."""
    listed = (getattr(args, "detail", None) or {}).get("steps", [])
    return "\n".join(f"{s['name']}: {s['seconds']:.1f}s {s['outcome']}" + (f" ({s['why']})" if s.get("why") else "")
                     for s in listed)
