"""The pass mark, the calibration and the size limit `policy` recommends, each with the numbers behind it.

Both take plain rows and return a dict. With too little data the answer has "enough": False, the
count it has and the count it needs, and recommends nothing.
"""
import math

from . import calibration as points_of

CUTS = tuple(round(0.05 * step, 2) for step in range(1, 20))  # 0.05 to 0.95: the measured separation sits under 0.50
ANSWERED = 0.9  # reviewers must have answered this share of asks at a size for the size to be fine
MIN_BAND = 5    # asks in a size band before it says anything about that size


def _cut(cut: float, defects, clean, settings: dict, points=()) -> dict:
    """points: review.calibration, used for the configured mark only, which holds what review compares."""
    marks = {"threshold": cut, "calibration": list(points)}
    unsafe = sum(points_of.passes(marks, row["score"]) and not row["caught"] and not row["false_alarm"]
                 for row in defects)
    blocked = sum(bool(row["false_alarm"]) or not points_of.passes(marks, row["score"]) for row in clean)
    shares = unsafe / len(defects), blocked / len(clean)
    return {"cut": cut, "unsafe": unsafe, "unsafe_share": shares[0], "clean_blocked": blocked,
            "clean_blocked_share": shares[1],
            "meets": shares[0] <= settings["max_unsafe_pass"] and shares[1] <= settings["max_clean_blocked"]}


def thresholds(settings: dict, eval_rows, configured: float, points=()) -> dict:
    """What each pass mark from 0.05 to 0.95 would have done on the eval answers, the lowest one that
    meets both limits in settings (the policy block), and what the configured mark does on the same data.

    An unsafe pass is a blocking defect case that would have merged: scored at or over the cut with no
    blocking finding. A clean case is blocked by a blocking finding or by a score under the cut. Rows
    are eval_results rows; a blocking defect row is one whose false_alarm is set (eval leaves it empty
    on a minor defect), and a row with caught or false_alarm had a blocking finding. Errors and answers
    without a score are left out."""
    scored = [row for row in eval_rows if not row["error"] and row["score"] is not None]
    defects = [row for row in scored if row["label"] == "defect" and row["false_alarm"] is not None]
    clean = [row for row in scored if row["label"] == "clean"]
    out = {"enough": min(len(defects), len(clean)) >= settings["min_cases"], "defects": len(defects),
           "clean": len(clean), "needed": settings["min_cases"], "cuts": [], "recommended": None, "configured": None}
    if out["enough"]:
        out["cuts"] = [_cut(cut, defects, clean, settings) for cut in CUTS]
        out["recommended"] = next((cut["cut"] for cut in out["cuts"] if cut["meets"]), None)
        out["configured"] = _cut(configured, defects, clean, settings, points)
    return out


def _safe(row) -> bool:
    """Safe to merge: a clean case, or a defect of severity minor (eval leaves false_alarm empty on those)."""
    return row["label"] == "clean" or (row["label"] == "defect" and row["false_alarm"] is None)


def calibration(settings: dict, eval_rows) -> dict:
    """The review.calibration the eval answers support. eval_rows are one eval run's results; the scored
    ones (no error, a score) are the cases. For each raw cut, the cases scored at or over it and how many
    were safe, with the smoothed share (safe + 1) / (cases + 2); a cut with no case has no share. The
    points are built from the rows with a share, rounded down to two places. A point is made no higher
    than the share at any higher cut whose cases include an unsafe one, so no point says more than the
    scores above it show. A higher cut whose cases were all safe lowers nothing: its smaller share only
    says there were fewer cases, and its point is the one under it. A point is kept where the number
    rises. It needs policy.min_cases safe cases and as many unsafe ones, as the pass mark does, or it
    recommends none: a run with no unsafe case would show every score as safe."""
    scored = [row for row in eval_rows if not row["error"] and row["score"] is not None]
    rows = []
    for cut in CUTS:
        over = [row for row in scored if row["score"] >= cut]
        safe = sum(map(_safe, over))
        rows.append({"cut": cut, "cases": len(over), "safe": safe,
                     "share": (safe + 1) / (len(over) + 2) if over else None})
    good = sum(map(_safe, scored))
    out = {"enough": min(good, len(scored) - good) >= settings["min_cases"], "cases": len(scored), "safe": good,
           "unsafe": len(scored) - good, "needed": settings["min_cases"], "rows": rows, "recommended": None}
    if out["enough"]:
        capped, low = [], 1.0  # low: the smallest share at this cut or over it among cuts that hold an unsafe case
        for row in reversed([row for row in rows if row["share"] is not None]):
            if row["safe"] < row["cases"]:
                low = min(low, row["share"])
            capped.insert(0, [row["cut"], math.floor(min(low, row["share"]) * 100) / 100])
        points = []
        for cut, share in capped:
            if not points or share > points[-1][1]:
                points.append([cut, share])
        out["recommended"] = points or None
    return out


def size_limit(settings: dict, sizes) -> dict:
    """The largest diff size at which reviewers still answered ANSWERED of the asks. sizes are the
    size bands benchreview.by_size returns, smallest first. A band with fewer than MIN_BAND asks is
    not judged. The walk stops at the first judged band under the line; when even the open-ended
    band passes, no limit was seen and none is recommended."""
    judged = [band for band in sizes if band["asked"] >= MIN_BAND]
    out = {"enough": sum(band["asked"] for band in judged) >= settings["min_cases"],
           "asked": sum(band["asked"] for band in judged), "needed": settings["min_cases"], "recommended": None,
           "stopped_at": None, "no_limit_seen": False,
           "too_few": [band["up_to"] for band in sizes if band["asked"] < MIN_BAND]}
    if not out["enough"]:
        return out
    for band in judged:
        if band["answered_share"] < ANSWERED:
            out["stopped_at"] = {"up_to": band["up_to"], "asked": band["asked"],
                                 "answered": band["asked"] - band["timed_out"], "share": band["answered_share"]}
            break
        out["recommended"], out["no_limit_seen"] = band["up_to"], band["up_to"] is None
    return out


def rounds(settings: dict, payoff: dict) -> dict:
    """Whether each later round pays for itself. payoff is benchreview.round_payoff. A round "pays"
    when it changed a result at least once: it raised a head's first blocking finding or turned a
    head's result around. It "never pays" when min_cases heads or more reached it and it changed none."""
    out = {}
    for number, got in payoff.items():
        enough = got["heads"] >= settings["min_cases"]
        verdict = "not enough data" if not enough else "pays" if got["changed"] else "never pays"
        out[number] = {**got, "enough": enough, "needed": settings["min_cases"], "verdict": verdict,
                       "seconds_per_change": round(got["seconds"] / got["changed"], 3) if got["changed"] else None}
    return out


def solvers(settings: dict, resolutions) -> dict:
    """Which solver's resolutions verify most often. resolutions are rows of the resolutions table.
    A solver needs min_cases attempts to be compared; the best is the highest smoothed rate among those."""
    named = [row for row in resolutions if row["solver"]]
    found = {}
    for name in sorted({row["solver"] for row in named}):
        mine = [row for row in named if row["solver"] == name]
        verified = sum(bool(row["verified"]) for row in mine)
        found[name] = {"attempts": len(mine), "verified": verified, "rate": verified / len(mine),
                       "enough": len(mine) >= settings["min_cases"]}
    known = [name for name, got in found.items() if got["enough"]]
    best = max(known, key=lambda name: (found[name]["verified"] + 1) / (found[name]["attempts"] + 2), default=None)
    return {"solvers": found, "best": best, "needed": settings["min_cases"], "no_solver": len(resolutions) - len(named)}
