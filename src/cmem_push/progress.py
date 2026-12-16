"""Progress lines: one short line on stderr, with the clock time, at each moment a person waiting would
want to know about (a step starts or ends, a reviewer is asked, a finding is put to the proof, a configured
command starts). stdout is left alone, so `--json` still prints one JSON object there.

    progress.say("asking codex: piece 3 of 101")
    2026-12-16T09:14:03+00:00 asking codex: piece 3 of 101

A line holds names, counts and numbers only: never text from a model, a pull request, a finding or a file,
which can hold anything, a secret among it. The hourly log uses the same clock time (stamped).
"""
import sys
from datetime import datetime, timezone


def stamped(line) -> str:
    return f"{datetime.now(timezone.utc).isoformat(timespec='seconds')} {line}"


def say(line, stream=None) -> None:
    """One line, written whole and flushed at once, so lines from parallel lanes do not run together."""
    out = stream or sys.stderr
    out.write(stamped(line) + "\n")
    out.flush()
