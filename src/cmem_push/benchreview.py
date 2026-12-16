"""What the ledger says about review itself: the review section of `bench`.

Every function takes review rows as records.reviews returns them (each with its "findings") and,
where it needs them, the ledger runs of the review command. Nothing here reads or writes.

A head is one commit of a PR. It passed when a reviewer answered, no round on it raised a blocking
finding that was not disputed (one disputed does not block, as in review), and its last answered
round scored at or over the threshold: with review.calibration given, the probability calibration.py
makes of the raw score, as review compared it. Several rows in one round
(a PR reviewed in pieces) count as one round with the lowest score.
"""
import re
from statistics import median

from . import calibration
from .benchstats import ENOUGH, flag

TIMEOUT_SHARE = 0.30  # a reviewer that times out more often than this is flagged
EDGES = (5000, 10000, 15000, 20000, 28000, 35000, 50000, 75000, 100000)  # diff bytes; anything over is "larger"
_TIMED_OUT = re.compile(r"timed out|no answer in \d+ ?s", re.I)


def _heads(rows) -> dict:
    """{(pr, sha): {round: [rows]}} in the order the heads were first reviewed."""
    heads = {}
    for row in rows:
        heads.setdefault((row["pr"], row["sha"]), {}).setdefault(row["round"], []).append(row)
    return heads


def _blocking(row) -> int:
    """The row's blocking findings that blocked: review recorded a disputed one as dismissed with a note
    that starts "disputed:", and a disputed finding does not block."""
    return row["blocking"] - sum(finding["severity"] == "blocking" and finding["outcome"] == "dismissed"
                                 and (finding.get("note") or "").startswith("disputed:") for finding in row["findings"])


def _round(rows):
    """(blocking findings, lowest score or None, seconds) of the answered rows of one round, or None."""
    answered = [row for row in rows if not row["error"]]
    if not answered:
        return None
    scores = [row["score"] for row in answered]
    return (sum(_blocking(row) for row in answered), None if None in scores else min(scores),
            sum(row["seconds"] for row in answered))


def _passed(rounds: list, threshold: float, points=()) -> bool:
    """rounds: the answered rounds of one head, in order. points: review.calibration."""
    last = rounds[-1][1] if rounds else None
    marks = {"threshold": threshold, "calibration": list(points)}
    return calibration.passes(marks, last) and not any(blocking for blocking, _, _ in rounds)


def _answered(by_round: dict) -> list:
    return [got for got in (_round(by_round[number]) for number in sorted(by_round)) if got is not None]


def _spread(values) -> dict:
    return {"median": median(values) if values else None, "max": max(values) if values else None}


def prs(rows, threshold: float, points=()) -> dict:
    """Rounds per PR, and how many heads a PR took to pass."""
    rounds, heads, passed_at = {}, {}, {}
    for (pr, _sha), by_round in _heads(rows).items():
        rounds[pr] = rounds.get(pr, 0) + len(by_round)
        heads[pr] = heads.get(pr, 0) + 1
        if pr not in passed_at and _passed(_answered(by_round), threshold, points):
            passed_at[pr] = heads[pr]
    return {"prs": len(rounds), "rounds_per_pr": _spread(list(rounds.values())),
            "heads_to_pass": {"passed": len(passed_at), **_spread(list(passed_at.values())),
                              "not_passed": len(rounds) - len(passed_at)}}


def later_rounds(rows, threshold: float, points=()) -> dict:
    """What rounds two and up did: how often one raised a head's first blocking finding, how often the
    head's decision after them differs from the decision after round one, and the seconds they took."""
    out = {"heads": 0, "rounds": 0, "new_blocking": 0, "changed_decision": 0, "seconds": 0.0}
    for by_round in _heads(rows).values():
        rounds = _answered(by_round)
        if len(rounds) < 2:
            continue
        out["heads"] += 1
        out["rounds"] += len(rounds) - 1
        out["seconds"] += sum(seconds for _, _, seconds in rounds[1:])
        out["new_blocking"] += not rounds[0][0] and any(blocking for blocking, _, _ in rounds[1:])
        out["changed_decision"] += _passed(rounds[:1], threshold, points) != _passed(rounds, threshold, points)
    out["seconds"] = round(out["seconds"], 3)
    return out


def round_payoff(rows, threshold: float, points=()) -> dict[int, dict]:
    """Per later round (2, 3, ...): the heads that reached it, how often it raised the head's first
    blocking finding, how often it changed the head's result, the heads where it did either, and its seconds."""
    out = {}
    for by_round in _heads(rows).values():
        rounds = _answered(by_round)
        for at in range(1, len(rounds)):
            got = out.setdefault(at + 1, {"heads": 0, "new_blocking": 0, "changed_decision": 0, "changed": 0,
                                          "seconds": 0.0})
            new = bool(rounds[at][0]) and not any(blocking for blocking, _, _ in rounds[:at])
            flipped = _passed(rounds[:at], threshold, points) != _passed(rounds[:at + 1], threshold, points)
            got["heads"] += 1
            got["new_blocking"] += new
            got["changed_decision"] += flipped
            got["changed"] += new or flipped
            got["seconds"] = round(got["seconds"] + rounds[at][2], 3)
    return dict(sorted(out.items()))


def _field(run: dict, name: str, default=None):
    """A Run field from a run's detail: at the top level, or under "run"."""
    detail = run.get("detail") if isinstance(run.get("detail"), dict) else {}
    inner = detail.get("run") if isinstance(detail.get("run"), dict) else {}
    return detail.get(name, inner.get(name, default))


def _timeouts(run: dict) -> list:
    listed = _field(run, "timed_out", [])
    return [name for name in listed if isinstance(name, str)] if isinstance(listed, list) else []


def reviewers(rows, runs) -> dict[str, dict]:
    """Per reviewer: answers, timeouts, other errors and the share of asks that timed out. A timeout
    is a review row whose error says so or a name in a review run's timed_out list, whichever count is
    larger: the two record the same event, and not every version writes both."""
    names = sorted({row["reviewer"] for row in rows} | {name for run in runs for name in _timeouts(run)})
    out = {}
    for name in names:
        mine = [row for row in rows if row["reviewer"] == name]
        answered = [row for row in mine if not row["error"]]
        slow = sum(bool(_TIMED_OUT.search(row["error"])) for row in mine if row["error"])
        timed_out = max(slow, sum(_timeouts(run).count(name) for run in runs))
        asked = len(mine) - slow + timed_out
        out[name] = {"answered": len(answered), "timed_out": timed_out, "errors": len(mine) - len(answered) - slow,
                     "asked": asked, "timeout_rate": timed_out / asked if asked else None,
                     "median_seconds": median(row["seconds"] for row in answered) if answered else None,
                     "enough": asked >= ENOUGH}
    return out


def _size(run: dict):
    detail = run.get("detail") if isinstance(run.get("detail"), dict) else {}
    size = detail.get("size") if isinstance(detail.get("size"), dict) else {}
    found = detail.get("diff_bytes", size.get("bytes"))
    return found if isinstance(found, int) and not isinstance(found, bool) and found >= 0 else None


def by_size(rows, runs) -> dict:
    """Reviewer timeouts by the size of the diff under review, one entry per size band that has runs.
    The answers of a run are its review rows (linked by run_id, or listed under "reviews" in the run's
    detail). A run with no linked row counts one answer when it reached a verdict (ok or failed) and
    none when it was blocked, which can only undercount the answers."""
    bands, unknown = {}, {"runs": 0, "asked": 0, "timed_out": 0}
    for run in runs:
        listed = _field(run, "reviews", [])
        ids = set(listed) if isinstance(listed, list) else set()
        linked = [row for row in rows if row["run_id"] == run["id"] or row["id"] in ids]
        answered = sum(not row["error"] for row in linked) if linked else int(run["outcome"] in ("ok", "failed"))
        slow, size = len(_timeouts(run)), _size(run)
        edge = None if size is None else next((edge for edge in EDGES if size <= edge), 0)
        band = unknown if size is None else bands.setdefault(edge, {"up_to": edge or None, "runs": 0, "asked": 0,
                                                                    "timed_out": 0})
        band["runs"] += 1
        band["asked"] += answered + slow
        band["timed_out"] += slow
    sizes = [bands[edge] for edge in sorted(bands, key=lambda edge: edge or float("inf"))]
    for band in sizes:
        band["answered_share"] = (band["asked"] - band["timed_out"]) / band["asked"] if band["asked"] else None
    return {"sizes": sizes, "unknown_size": unknown}


def findings(rows) -> dict:
    """Findings later fixed, dismissed, or still open."""
    said = [finding["outcome"] for row in rows for finding in row["findings"]]
    return {outcome: said.count(outcome) for outcome in ("fixed", "dismissed", "open")}


def duplicates(rows) -> list[dict]:
    """Rounds answered more than once on one head: a review repeated on an unchanged commit."""
    out = []
    for (pr, sha), by_round in _heads(rows).items():
        for number in sorted(by_round):
            answered = [row for row in by_round[number] if not row["error"]]
            if len(answered) > 1:
                out.append({"pr": pr, "sha": sha, "round": number, "times": len(answered),
                            "seconds": round(sum(row["seconds"] for row in answered[1:]), 3)})
    return out


def cost(rows, runs) -> dict:
    """What review cost, each dollar once: JEV as the runs recorded it. A review row's cost is its round's
    share of that same JEV spend, so it is added only when no run that recorded a cost holds the row (a
    run that was killed leaves rows and no cost of its own). The reviewer CLIs report no cost, so theirs
    is not measured (None), never shown as a dollar figure."""
    def number(value) -> bool:
        return isinstance(value, (int, float)) and not isinstance(value, bool)

    known, priced, held = [], set(), set()  # held: rows listed by a run that recorded its cost
    for run in runs:
        value, listed = _field(run, "jev_cost"), _field(run, "reviews", [])
        if number(value):
            known.append(value)
            priced.add(run["id"])
            held.update(listed if isinstance(listed, list) else [])
    from_rows = sum(row["cost"] for row in rows if number(row.get("cost"))
                    and row["run_id"] not in priced and row["id"] not in held)
    calls = [_field(run, "jev_calls", 0) for run in runs]
    return {"jev_cost": round(sum(known) + from_rows, 6), "jev_cost_from_rows": round(from_rows, 6),
            "jev_calls": sum(value for value in calls if isinstance(value, int)),
            "runs_without_jev_cost": len(runs) - len(known),
            "reviewer_cost": None, "reviewer_cost_measured": False}


def flags(by_reviewer: dict, repeated: list) -> list[dict]:
    """"drop from the order" and "duplicate work", each with its numbers."""
    out = [flag("drop from the order", name, f"timed out {got['timed_out']} of {got['asked']} times it was asked "
                f"({got['timeout_rate']:.0%})", asked=got["asked"], timed_out=got["timed_out"],
                timeout_rate=got["timeout_rate"])
           for name, got in by_reviewer.items() if got["enough"] and got["timeout_rate"] > TIMEOUT_SHARE]
    out += [flag("duplicate work", f"PR #{item['pr']} at {item['sha'][:8]}",
                 f"was reviewed {item['times']} times in round {item['round']}, {item['seconds']:.1f}s spent on the "
                 "repeats", **{key: item[key] for key in ("times", "round", "seconds")}) for item in repeated]
    return out
