"""Where the runs in the ledger spend their time: the numbers `bench` prints.

Every function takes runs as ledger.recent_runs returns them and reads nothing itself. Fewer than
ENOUGH runs of a thing is marked "enough": False, and no flag is raised on it: too little data is
never a clean result.
"""
import math
import re
from datetime import datetime, timedelta, timezone
from statistics import median

from . import CmemError

ENOUGH = 20       # runs of a command or a step before bench says anything about it
SLOW_STEP = 30.0  # seconds: a step that never fails and has a median over this is flagged
OUTCOMES = ("ok", "failed", "blocked")
_SPAN = re.compile(r"([1-9]\d*)([hdw])")
_HOURS = {"h": 1, "d": 24, "w": 24 * 7}


def since(text: str, now: datetime) -> datetime:
    """The start of the window for --since: 12h, 30d or 2w before now."""
    found = _SPAN.fullmatch(str(text))
    if not found:
        raise CmemError(f"--since takes a whole number and h, d or w, such as 30d; got {text!r}", exit_code=2)
    return now - timedelta(hours=int(found[1]) * _HOURS[found[2]])


def when(stamp) -> datetime:
    """A ledger timestamp as a time in UTC. One that cannot be read is blocked, not skipped: a run
    left out without a word would make every count wrong."""
    try:
        at = datetime.fromisoformat(str(stamp))
    except ValueError:
        raise CmemError(f"cannot read the ledger: a run's started_at is not a time ({stamp!r})") from None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def window(runs, start: datetime) -> list[dict]:
    """The runs that started at start or later."""
    return [run for run in runs if when(run["started_at"]) >= start]


def percentile(values, share: float):
    """The value at share of the way up (nearest rank), or None for no values."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)] if ordered else None


def commands(runs) -> dict[str, dict]:
    """Per command: runs, outcomes, median and 90th-percentile seconds."""
    out = {}
    for name in sorted({run["command"] for run in runs}):
        mine = [run for run in runs if run["command"] == name]
        seconds = [run["duration_ms"] / 1000 for run in mine]
        out[name] = {"runs": len(mine),
                     "outcomes": {outcome: sum(run["outcome"] == outcome for run in mine) for outcome in OUTCOMES},
                     "median_seconds": median(seconds), "p90_seconds": percentile(seconds, 0.9),
                     "enough": len(mine) >= ENOUGH}
    return out


def _entries(run):
    """(readable step entries, how many were not readable) for one run."""
    listed = run["detail"].get("steps", []) if isinstance(run.get("detail"), dict) else []
    if not isinstance(listed, list):
        return [], 1
    good = [entry for entry in listed if isinstance(entry, dict) and isinstance(entry.get("name"), str)
            and isinstance(entry.get("seconds"), (int, float)) and isinstance(entry.get("outcome"), str)]
    return good, len(listed) - len(good)


def unreadable_steps(runs) -> int:
    """Step lists and step entries that could not be read, so the report can say what it left out."""
    return sum(_entries(run)[1] for run in runs)


def steps(runs) -> dict[str, dict]:
    """Per step, named "command/step": how often it ran, how often it failed something, and the
    seconds it cost for each failure it caught (None when it caught none)."""
    seen = {}
    for run in runs:
        for entry in _entries(run)[0]:
            seen.setdefault(f"{run['command']}/{entry['name']}", []).append(entry)
    out = {}
    for name in sorted(seen):
        ran = [entry for entry in seen[name] if entry["outcome"] != "skipped"]
        failed = sum(entry["outcome"] == "failed" for entry in ran)
        total = round(sum(entry["seconds"] for entry in ran), 3)
        out[name] = {"ran": len(ran), "skipped": len(seen[name]) - len(ran), "failed": failed,
                     "blocked": sum(entry["outcome"] == "blocked" for entry in ran),
                     "median_seconds": median(entry["seconds"] for entry in ran) if ran else None,
                     "seconds": total, "seconds_per_failure": round(total / failed, 3) if failed else None,
                     "enough": len(ran) >= ENOUGH}
    return out


def flag(name: str, what: str, text: str, **numbers) -> dict:
    """One finding of waste, with the numbers it stands on."""
    return {"flag": name, "what": what, "numbers": numbers, "text": f"{name}: {what} {text}"}


def step_flags(found: dict) -> list[dict]:
    """"never fires": a step with ENOUGH runs or more, no failures and a median over SLOW_STEP seconds."""
    return [flag("never fires", name, f"ran {got['ran']} times, failed nothing, median {got['median_seconds']:.1f}s",
                 ran=got["ran"], failed=0, median_seconds=got["median_seconds"])
            for name, got in found.items()
            if got["enough"] and not got["failed"] and got["median_seconds"] > SLOW_STEP]
