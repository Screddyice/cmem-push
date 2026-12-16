"""Use the measurements to decide. Everything here recommends; nothing here changes a setting.

    ranking = rank(config, ledger, reviewers, change)    # Ranking(order, basis, detail), or None

review imports rank lazily and asks it for the reviewer order. None means there is not enough data
to rank, and the caller keeps the order it had.

Per reviewer, from the eval results (the newest answer for each case) and the live reviews:

    utility = catch rate - false_alarm_weight x false-alarm rate - seconds_weight x median seconds / 200

The catch rate is over every defect case the reviewer was asked, with an error counted as a miss.
Both rates are smoothed as (hits + 1) / (cases + 2). A reviewer needs policy.min_cases cases, at
least one of them a defect case and one an answered clean case, to be ranked: a rate with no case
under it is None, never the prior 0.5. One whose error rate is over policy.max_error_rate is not ranked.
"""
import inspect
from dataclasses import dataclass
from statistics import median

from . import evalstats, records

RANKED, TOO_FEW, TOO_MANY_ERRORS = "ranked", "not enough data", "error rate over the limit"
SLOWEST = 200  # seconds: the reviewer time limit, which the seconds term is measured against


@dataclass(frozen=True)
class Ranking:
    order: list   # every reviewer that was given: ranked ones best first, then the ones that could not be ranked
    basis: str    # one line on what the order stands on
    detail: dict  # {reviewer: its numbers and its "status"}


def _smooth(hits: int, cases: int) -> float:
    return (hits + 1) / (cases + 2)


def measure(settings: dict, eval_rows, review_rows, reviewers=None) -> dict[str, dict]:
    """Each reviewer's numbers and whether it can be ranked. settings is the config's policy block;
    eval_rows hold one answer per case and reviewer; review_rows are live reviews. Without reviewers,
    everyone found in the rows is measured."""
    names = reviewers if reviewers is not None else sorted({row["reviewer"] for row in [*eval_rows, *review_rows]})
    out = {}
    for name in names:
        mine = [row for row in eval_rows if row["reviewer"] == name]
        live = [row for row in review_rows if row["reviewer"] == name]
        defects = [row for row in mine if row["label"] == "defect"]
        clean = [row for row in mine if row["label"] == "clean" and not row["error"]]
        caught = sum(bool(row["caught"]) and not row["error"] for row in defects)
        alarms = sum(bool(row["false_alarm"]) for row in clean)
        seconds = [row["seconds"] for row in [*mine, *live] if not row["error"]]
        errors, asked = sum(bool(row["error"]) for row in [*mine, *live]), len(mine) + len(live)
        got = {"cases": len(mine), "needed": settings["min_cases"], "defects": len(defects), "caught": caught,
               "catch_rate": _smooth(caught, len(defects)) if defects else None,
               "clean": len(clean), "false_alarms": alarms,
               "false_alarm_rate": _smooth(alarms, len(clean)) if clean else None,
               "median_seconds": median(seconds) if seconds else None, "live_reviews": len(live),
               "errors": errors, "asked": asked, "error_rate": errors / asked if asked else None, "utility": None}
        # a rate with no case under it is only the smoothing prior, never a measurement
        short = (f"{len(mine)} of {settings['min_cases']} cases" if len(mine) < settings["min_cases"]
                 else "no defect case" if not defects else "no clean case answered" if not clean else None)
        if short:
            got["status"], got["why"] = TOO_FEW, short
        else:
            got["utility"] = (got["catch_rate"] - settings["false_alarm_weight"] * got["false_alarm_rate"]
                              - settings["seconds_weight"] * (got["median_seconds"] or 0) / SLOWEST)
            got["status"] = TOO_MANY_ERRORS if got["error_rate"] > settings["max_error_rate"] else RANKED
        out[name] = got
    return out


def _db(ledger):
    """Where to read: None for the channel's own ledger (also when the ledger module is passed), else a path."""
    return None if ledger is None or inspect.ismodule(ledger) else ledger


def measured(config: dict, ledger=None, reviewers=None) -> dict[str, dict]:
    """measure() on what the ledger holds: the newest eval answer per case and reviewer, and every live review."""
    db = _db(ledger)
    return measure(config["policy"], evalstats.latest(records.eval_results(suite="review", db=db)),
                   records.reviews(db=db), reviewers)


def rank(config: dict, ledger, reviewers, change=None) -> Ranking | None:
    """The order to ask reviewers in, or None when fewer than two of them can be ranked. order holds
    every reviewer given: the ranked ones by utility, then those with too little data in the order they
    came, then those over the error limit, so the caller never ends up with fewer reviewers than it had.
    change is what is under review; the cases are too few to rank by kind of change, so it is not used yet."""
    names = list(dict.fromkeys(reviewers))
    detail = measured(config, ledger, names)
    by_status = {status: [name for name in names if detail[name]["status"] == status]
                 for status in (RANKED, TOO_FEW, TOO_MANY_ERRORS)}
    if len(by_status[RANKED]) < 2:
        return None
    best = sorted(by_status[RANKED], key=lambda name: -detail[name]["utility"])
    settings = config["policy"]
    basis = (f"{len(best)} of {len(names)} reviewers ranked from eval results and live reviews: catch rate - "
             f"{settings['false_alarm_weight']:g} x false-alarm rate - {settings['seconds_weight']:g} x median seconds / "
             f"{SLOWEST}; a reviewer needs {settings['min_cases']} cases and an error rate of "
             f"{settings['max_error_rate']:.0%} or less")
    return Ranking(best + by_status[TOO_FEW] + by_status[TOO_MANY_ERRORS], basis, detail)
