"""The number a merge score is judged by: JEV's raw score, or the probability review.calibration gives it.

    compared(review, raw)   what is compared with review.threshold
    passes(review, raw)     compared(review, raw) >= review.threshold, False for no score
    told(review, raw)       "0.83", or "probability 0.85 (raw score 0.43)" with a calibration
    extra(review, raw)      {} or {"probability": 0.85, "compared": "probability"}, for what is stored

review is the review settings (or any mapping with "threshold" and "calibration"). review.calibration
is a list of [raw score, probability] points, raw scores rising: a raw score takes the probability of the
highest point at or under it, and 0 under the first point. Unset (an empty list), the raw score itself is
compared, as it always was. Stored scores stay raw. Every reader that holds a stored score against the
pass mark (judging, a remembered verdict, a kept piece, bench, policy) asks here, so they all agree.
"""


def points(review) -> list:
    return list(review.get("calibration") or [])


def compared(review, raw) -> float | None:
    if raw is None:
        return None
    found = points(review)
    if not found:
        return raw
    probability = 0.0
    for at, said in found:
        if raw < at:
            break
        probability = float(said)
    return probability


def passes(review, raw) -> bool:
    number = compared(review, raw)
    return number is not None and number >= review["threshold"]


def told(review, raw) -> str:
    if not points(review):
        return f"{raw:.2f}"
    return f"probability {compared(review, raw):.2f} (raw score {raw:.2f})"


def extra(review, raw) -> dict:
    if not points(review) or raw is None:
        return {}
    return {"probability": compared(review, raw), "compared": "probability"}


def check(value) -> str | None:
    """What is wrong with a review.calibration value, or None."""
    if not isinstance(value, list):
        return "must be a list of [raw score, probability] pairs"
    last = None
    for pair in value:
        if not (isinstance(pair, list) and len(pair) == 2
                and all(isinstance(n, (int, float)) and not isinstance(n, bool) and 0 <= n <= 1 for n in pair)):
            return "must be a list of [raw score, probability] pairs, each number from 0 to 1"
        if last is not None and pair[0] <= last[0]:
            return "must have its raw scores strictly rising"
        if last is not None and pair[1] < last[1]:
            return "must not have a probability fall as the raw score rises"
        last = pair
    return None
