"""One head of one pull request, judged: rounds of review and scoring until it passes, fails or runs out.

    outcome = judging.judge(run, cfg, order, Subject(pr_text=..., diff=..., stat=..., checks=...), earlier)
    outcome.decision   "pass", "fail" or "unsure"
    outcome.rounds     every round, each with what was sent (parts), who answered, the findings and the score

A round asks the first reviewer in the order that answers and scores that round's evidence once. A
blocking finding fails the head whatever the score. A score at or over review.threshold passes. Under
it, the next round asks a different reviewer, up to review.max_rounds. Nobody answering, or a score
that could not be had, raises ReviewBlocked (exit 3): neither is ever a pass.
"""
import dataclasses
from dataclasses import dataclass, field

from . import briefing, reviewing

PASS, FAIL, UNSURE = "pass", "fail", "unsure"
CONFIRMED, DISPUTED, UNPROVEN = "confirmed", "disputed", "unproven"


@dataclass
class Subject:
    """What is reviewed and what goes with it. The texts are built by briefing.py and context.py."""
    pr_text: str
    diff: str
    stat: str = ""
    checks: str = ""
    rules: str = ""
    lessons: str = ""
    flagged: str = ""
    threads: list = field(default_factory=list)
    threads_cut: bool = False


@dataclass
class Item:
    """One finding as the review tracks it. state is set when a blocking finding was put to the proof."""
    severity: str
    text: str
    flagged: bool = False
    reviewer: str = ""
    round: int = 0
    piece: int = 0
    state: str = ""
    why: str = ""
    test: str = ""
    id: int | None = None

    @property
    def blocks(self) -> bool:
        return self.severity == "blocking" and self.state != DISPUTED

    def label(self) -> str:
        return f"[{self.severity}{', no label given' if self.flagged else ''}] {self.text}"

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)


@dataclass
class Part:
    """One thing a reviewer was sent, the whole diff or one piece of it, with its review and score."""
    review: reviewing.Review
    score: float | None
    items: list
    index: int = 0
    total: int = 0


@dataclass
class Round:
    number: int
    parts: list

    @property
    def items(self) -> list:
        return [item for part in self.parts for item in part.items]

    @property
    def reviewers(self) -> list:
        return list(dict.fromkeys(part.review.reviewer for part in self.parts))

    @property
    def score(self) -> float | None:
        """The lowest score of the round's parts."""
        return min((part.score for part in self.parts), default=None)


@dataclass
class Outcome:
    decision: str
    reason: str
    rounds: list

    @property
    def score(self) -> float | None:
        return self.rounds[-1].score if self.rounds else None


def judge(run, cfg, order, subject: Subject, earlier=(), on_round=None) -> Outcome:
    """Review and score subject until it passes, fails or the rounds run out. earlier is what is already
    known about this pull request's findings from other heads, one line each. on_round(round) is called
    as each round ends, so the caller can record it before the next one starts."""
    threshold, left, rounds, said = cfg.review.threshold, list(order), [], list(earlier)
    for number in range(1, cfg.review.max_rounds + 1):
        ask = [peer for peer in left if peer not in run.skipped]
        if rounds and not ask:
            return Outcome(UNSURE, f"the score was {rounds[-1].score:.2f} after round {number - 1} and no other "
                           "reviewer is left to ask", rounds)
        current = _round(run, cfg, number, ask, subject, said)
        rounds.append(current)
        if on_round:
            on_round(current)
        blocking = [item for item in current.items if item.blocks]
        if blocking:
            return Outcome(FAIL, f"{len(blocking)} blocking finding{'' if len(blocking) == 1 else 's'} in round "
                           f"{number}", rounds)
        if current.score >= threshold:
            return Outcome(PASS, f"no blocking finding and a merge score of {current.score:.2f} in round {number}",
                           rounds)
        left = [peer for peer in left if peer not in current.reviewers]
        said += [f"round {number}, {item.reviewer}: {item.label()} ({item.state or 'open'})" for item in current.items]
    return Outcome(UNSURE, f"the score stayed under {threshold} after {len(rounds)} rounds", rounds)


def _round(run, cfg, number, ask, subject, said) -> Round:
    raised = briefing.raised_text(subject.threads, said, subject.threads_cut)
    instructions, content = briefing.build(subject.pr_text, subject.diff, subject.rules, raised, subject.lessons,
                                           subject.flagged)
    review = reviewing.ask_review(run, ask, instructions, content, cfg.review.author)
    items = [Item(found.severity, found.text, found.flagged, review.reviewer, number) for found in review.findings]
    return Round(number, [Part(review, _score(run, cfg, subject, review, items, said), items)])


def _score(run, cfg, subject, review, items, said) -> float:
    """This round's merge score, asked once. A disputed finding is shown to the scorer as disputed."""
    kept = [found for found, item in zip(review.findings, items) if item.state != DISPUTED]
    disputed = [f"disputed this round, so it does not block ({item.why}): {item.label()}" for item in items
                if item.state == DISPUTED]
    text = reviewing.evidence(subject.pr_text, subject.checks, subject.stat,
                              dataclasses.replace(review, findings=kept), [*said, *disputed])
    score = reviewing.merge_score(run, text, cfg.base or "the base branch")
    if score is None:
        raise reviewing.ReviewBlocked("JEV answered the merge-score question without a number, so there is no score")
    return score
