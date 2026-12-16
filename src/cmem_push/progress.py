"""Progress lines: one short line on stderr, with the clock time, at each moment a person waiting would
want to know about (a step starts or ends, a reviewer is asked, a finding is put to the proof, a configured
command starts). stdout is left alone, so `--json` still prints one JSON object there.

    progress.say("asking codex: piece 3 of 101")
    2026-12-16T09:14:03+00:00 asking codex: piece 3 of 101

A line holds names, counts and numbers only: never text from a model, a pull request, a finding or a file,
which can hold anything, a secret among it. The hourly log uses the same clock time (stamped).
"""
import contextlib
import sys
import threading
from datetime import datetime, timezone

_ONE_AT_A_TIME = threading.RLock()  # eval asks reviewers from several threads; a stream may call say() itself
_HERE = threading.local()  # what this thread's lines are about, set by about()


def stamped(line) -> str:
    return f"{datetime.now(timezone.utc).isoformat(timespec='seconds')} {line}"


@contextlib.contextmanager
def about(label):
    """Lines this thread says inside start with label ("piece 3, finding 2: "), so that lines from lanes
    that run at the same time still say what they are about. An empty label adds nothing."""
    before = getattr(_HERE, "label", "")
    _HERE.label = label
    try:
        yield
    finally:
        _HERE.label = before


def say(line, stream=None) -> None:
    """One line, written whole and flushed under a lock, so lines from parallel lanes do not run together.
    A line break inside the message becomes a space: nothing a caller passes can start a line of its own."""
    out, label = stream or sys.stderr, getattr(_HERE, "label", "")
    with _ONE_AT_A_TIME:
        out.write(stamped(" ".join(f"{label + ': ' if label else ''}{line}".split())) + "\n")
        out.flush()
