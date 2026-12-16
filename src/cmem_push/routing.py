"""Which reviewer is asked first.

    route = routing.route(run, cfg, author, summary, change)
    route.order        every reviewer that can be asked, best first
    route.routed_by    "policy", "jev" or "jury" (the jury's own order was kept)

policy.rank decides when it has enough measurements. It is imported only here and only when needed, so
an install without it, or with too little data, asks JEV to choose by what each reviewer is good at.
An unsure JEV answer keeps the jury's order. The author's own model family is never on the list
(jury.reviewers sees to that), and no reviewer at all is exit 3.
"""
import importlib
from dataclasses import dataclass

from . import jev, jury, reviewing

# What each reviewer is good at, for JEV to choose between. review.reviewers in the config replaces a line.
STRENGTHS = {
    "codex": "Careful with logic errors, edge cases, concurrency and tests that do not prove what they claim.",
    "cursor": "Good at changes that touch many files at once: broken call sites, renames and mismatched interfaces.",
    "devin": "Good at build, CI, scripts, dependencies and data migrations, and at following a change end to end.",
    "grok": "A blunt second opinion: security holes, unsafe defaults and claims the diff does not back up.",
    "claude": "Good at reading intent against the code: contract and documentation drift and unclear behaviour.",
}
UNKNOWN = "A reviewer on the jury's list with no description of what it is good at."
ASK = ("Which reviewer is best placed to find what is wrong with this pull request? Choose by what each "
       "reviewer is good at and by what the change touches.")


@dataclass(frozen=True)
class Route:
    order: list
    routed_by: str
    detail: str = ""


def route(run, cfg, author: str, summary: str, change=None) -> Route:
    """The reviewer order for one change. summary is what JEV reads: the PR text and the changed paths."""
    listed = jury.reviewers(author, run)
    if not listed:
        out = "; ".join(f"{peer}: {why}" for peer, why in run.skipped.items())
        raise reviewing.ReviewBlocked(f"every reviewer was skipped: {out}" if out else
                                      "no reviewer to ask: the jury listed none for this author")
    ranking = _ranking(run, cfg, listed, change)
    if ranking is not None:
        first = [peer for peer in dict.fromkeys(ranking.order) if peer in listed]
        return Route(first + [peer for peer in listed if peer not in first], "policy",
                     f"{ranking.basis}: {ranking.detail}")
    if len(listed) == 1:
        return Route(listed, "jury", "only one reviewer is available")
    described = {**STRENGTHS, **dict(cfg.review.reviewers)}
    question = {"type": "choice", "criteria": {peer: described.get(peer, UNKNOWN) for peer in listed},
                "instructions": ASK}
    try:
        result = jev.must_decide(summary, {"reviewer": question})
    except jev.JevError as exc:  # refused means nothing was sent; any other failure may still have been billed
        run.jev_calls += 0 if exc.refused else 1
        raise
    run.count_jev(result["cost"])
    choice = jev.settled(result["answers"]["reviewer"])
    if choice not in listed:
        return Route(listed, "jury", "JEV was unsure, so the jury's order was kept")
    return Route([choice] + [peer for peer in listed if peer != choice], "jev", f"JEV chose {choice}")


def _ranking(run, cfg, listed, change):
    """policy.rank's answer, or None: no policy module, too little data, or a failure (noted on run)."""
    try:
        rank = importlib.import_module(f"{__package__}.policy").rank
    except (ImportError, AttributeError):
        return None
    try:
        ranking = rank(cfg, None, list(listed), change)
        return ranking if ranking is not None and list(ranking.order) else None
    except Exception as exc:  # a broken ranking must not stop a review: the default order still stands
        run.notes.append(f"policy.rank failed ({type(exc).__name__}: {exc}); the JEV choice was kept")
        return None
