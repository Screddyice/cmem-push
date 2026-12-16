"""How long a change takes to move, and how often a scheduled run finds nothing to do: the flow
section of `bench`. Every function takes plain values and reads nothing itself.

A run says how it was started in its ledger detail: "scheduled" is true for a run a schedule
started, and "nothing_to_do" is true when it found no work. A run without "scheduled" is counted
as "trigger unknown" and is in neither share.
"""
from statistics import median

from .benchstats import ENOUGH, flag, percentile, when

IDLE_SHARE = 0.80  # scheduled runs with nothing to do above this share are flagged


def _detail(run: dict) -> dict:
    return run["detail"] if isinstance(run.get("detail"), dict) else {}


def scheduled(runs) -> dict[str, dict]:
    """Per command that has scheduled runs: how many, and how many of them had nothing to do."""
    out = {}
    for name in sorted({run["command"] for run in runs if _detail(run).get("scheduled") is True}):
        mine = [run for run in runs if run["command"] == name]
        timed = [run for run in mine if _detail(run).get("scheduled") is True]
        idle = sum(_detail(run).get("nothing_to_do") is True for run in timed)
        out[name] = {"scheduled": len(timed), "nothing_to_do": idle, "share": idle / len(timed),
                     "trigger_unknown": sum("scheduled" not in _detail(run) for run in mine),
                     "enough": len(timed) >= ENOUGH}
    return out


def flags(found: dict) -> list[dict]:
    """"runs too often": ENOUGH scheduled runs or more, and over IDLE_SHARE of them had nothing to do."""
    return [flag("runs too often", name, f"had nothing to do in {got['nothing_to_do']} of {got['scheduled']} "
                 f"scheduled runs ({got['share']:.0%})", scheduled=got["scheduled"],
                 nothing_to_do=got["nothing_to_do"], share=got["share"])
            for name, got in found.items() if got["enough"] and got["share"] > IDLE_SHARE]


def promotions(runs) -> list:
    """When staging went to production: the promote runs that ended ok, were not a dry run and did
    not say they had nothing to promote."""
    return sorted(when(run["started_at"]) for run in runs
                  if run["command"] == "promote" and run["outcome"] == "ok"
                  and _detail(run).get("nothing_to_do") is not True and _detail(run).get("dry_run") is not True)


def first_seen(rows) -> dict:
    """{pr: the earliest created_at among its rows}: when the ledger first knew of each PR."""
    seen = {}
    for row in rows:
        at = when(row["created_at"])
        seen[row["pr"]] = min(at, seen.get(row["pr"], at))
    return seen


def _hours(spans) -> dict:
    hours = [round(span.total_seconds() / 3600, 2) for span in spans]
    return {"prs": len(hours), "median_hours": median(hours) if hours else None, "p90_hours": percentile(hours, 0.9)}


def flow(opened: dict, landed: dict, promotions: list) -> dict:
    """Hours from opened to staged and from staged to promoted. opened and landed are {pr: time}. A
    landed PR whose opening time is missing, or is after it landed, is counted under opened_unknown."""
    to_staged = [landed[pr] - opened[pr] for pr in landed if pr in opened and opened[pr] <= landed[pr]]
    to_prod = [next(at for at in promotions if at >= staged) - staged
               for staged in landed.values() if any(at >= staged for at in promotions)]
    return {"opened_to_staged": _hours(to_staged), "staged_to_promoted": _hours(to_prod),
            "opened_unknown": len(landed) - len(to_staged), "not_promoted": len(landed) - len(to_prod)}
