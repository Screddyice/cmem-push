"""One head of one pull request, judged: rounds of review and scoring until it passes, fails or runs out.

    outcome = judging.judge(run, cfg, order, Subject(pr_text=..., diff=..., stat=..., checks=...), earlier)
    outcome.decision   "pass", "fail" or "unsure"
    outcome.rounds     every round, each with what was sent (parts), who answered, the findings and the score

A round asks the first reviewer in the order that answers and scores that round's evidence once. A
blocking finding fails the head whatever the score. A score at or over review.threshold passes (with
review.calibration set, the probability calibration.py gives the raw score is what is compared). Under
it, the next round asks a different reviewer, up to review.max_rounds. Nobody answering, or a score
that could not be had, raises ReviewBlocked (exit 3): neither is ever a pass.

A diff over limits.diff_bytes, or one no reviewer answered on, is cut into pieces of at most
limits.piece_bytes and each piece is reviewed and scored on its own. The head's score is its lowest
piece score, a blocking finding in any piece fails it, and a later round asks again only about the
pieces that did not pass, each of a reviewer that has not answered on that piece yet. When nobody
answers on a piece either, the pieces are cut once more, to half the size, before the review gives up.

Up to review.lanes pieces are in flight at once. A piece's review, second looks, proofs and score stay in
its lane, and the parts come back in piece order, so while every reviewer answers, the same
answers give the same outcome with any number of lanes. After a miss, timing decides who is asked first.
"""
import dataclasses
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from . import briefing, calibration, changes, jury, pieces, proc, progress, reviewing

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
    names: list = field(default_factory=list)   # every changed file
    file_map: object = None                      # () -> one line per changed file, asked for only when cut
    pairs: list = field(default_factory=list)   # split.pairs: sources and tests that stay in one piece
    passed: dict = field(default_factory=dict)  # piece digest -> the score it passed with on an earlier head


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
    harm: str = ""             # combined review only: what known.py's question says it could do
    known: dict | None = None  # combined review only: it goes out with the release, as this entry (known.py)

    @property
    def blocks(self) -> bool:
        return self.severity == "blocking" and self.state != DISPUTED and self.known is None

    def label(self) -> str:
        return f"[{self.severity}{', no label given' if self.flagged else ''}] {self.text}"

    def to_dict(self) -> dict:
        return {key: value for key, value in dataclasses.asdict(self).items() if value or key not in ("harm", "known")}


@dataclass
class Part:
    """One thing a reviewer was sent, the whole diff or one piece of it, with its review and score."""
    review: reviewing.Review
    score: float | None
    items: list
    index: int = 0
    total: int = 0
    looks: list = field(default_factory=list)  # (piece, reviewer) of each second look its findings got


@dataclass
class Round:
    number: int
    parts: list
    lowest: float | None = None  # with pieces: the lowest standing score of all pieces after this round

    @property
    def items(self) -> list:
        return [item for part in self.parts for item in part.items]

    @property
    def reviewers(self) -> list:
        return list(dict.fromkeys(part.review.reviewer for part in self.parts))

    @property
    def score(self) -> float | None:
        """The lowest score: of every piece as it stands, or of this round's parts."""
        return self.lowest if self.lowest is not None else min((part.score for part in self.parts), default=None)


@dataclass
class Outcome:
    decision: str
    reason: str
    rounds: list
    pieces: int = 0  # how many pieces the diff was reviewed in; 0 when it went whole
    reused: list = field(default_factory=list)   # the pieces kept from an earlier head, by number
    passes: dict = field(default_factory=dict)   # piece digest -> score, 0 for a piece that does not pass now

    @property
    def score(self) -> float | None:
        return self.rounds[-1].score if self.rounds else None


SECOND_LOOK = """One finding reported from another piece is listed under REPORTED FROM ANOTHER PIECE. It is about a
file in this piece. Check it against this piece's diff and report it as [blocking] only if this diff
shows it. If the diff does not show it, leave it out.

"""

NO_SUMMARY = "left out, because it was written before a finding of this review was disproven"
CHECKED = "left out, because it was written before the findings of this review were checked"


def digest(piece) -> str:
    """16 hex characters that stand for the change in one piece."""
    return changes.digest(piece["prefix"] + piece["diff"])


LET = ("confirmed by a failing test, judged to do none of the harms that hold a release, and going out as a known "
       "problem with an issue of its own")


class Unanswered(reviewing.ReviewBlocked):
    """No reviewer answered on what was sent. The diff may be cut smaller and asked again."""


class _Cut:
    """How the diff is sent: whole, or as pieces. smaller() moves to the next smaller cut."""

    def __init__(self, cfg, subject):
        self.subject, self.pieces, self.limit, self.files = subject, None, 0, None
        self.sizes = [cfg.limits.piece_bytes, max(cfg.limits.piece_bytes // 2, 1)]
        if len(subject.diff.encode("utf-8", "surrogateescape")) > cfg.limits.diff_bytes:
            self.smaller()

    @property
    def total(self) -> int:
        return len(self.pieces or [])

    def smaller(self) -> bool:
        sent = [piece["prefix"] + piece["diff"] for piece in self.pieces or []]
        while self.sizes:
            limit = self.sizes.pop(0)
            found = pieces.cut(self.subject.diff, limit, self.subject.pairs)
            # a smaller limit can give as many pieces and still other ones, so the pieces are compared, not counted
            if len(found) > 1 and [piece["prefix"] + piece["diff"] for piece in found] != sent:
                self.pieces, self.limit = found, limit
                self.files = self.files or (self.subject.file_map() if self.subject.file_map else self.subject.names)
                return True
        return False

    def kept(self, passed, review) -> dict:
        """Piece number -> score for the pieces that passed with this same diff before. A verdict needs
        at least one review, so when every piece passed before, none is kept. A stored 0 is the mark of a
        piece that did not pass, whatever a calibration would make of it."""
        found = {at: passed[digest(piece)] for at, piece in enumerate(self.pieces or [], 1)
                 if passed.get(digest(piece), 0) > 0 and calibration.passes(review, passed[digest(piece)])}
        return found if len(found) < self.total else {}

    def what(self) -> str:
        return f"a piece of {self.limit:,} bytes" if self.pieces else "the whole diff"


def judge(run, cfg, order, subject: Subject, earlier=(), on_round=None, prove=None, on_miss=None,
          weigh=None) -> Outcome:
    """Review and score subject until it passes, fails or the rounds run out. earlier is what is already
    known about this pull request's findings from other heads, one line each. on_round(round) is called
    as each round ends, so the caller can record it before the next one starts. prove(item) puts a
    blocking finding to the proof and sets its state; without it a blocking finding blocks as reported.
    on_miss(number, asked) is called for each reviewer that was asked in a round and gave no review, with
    its entry of Review.tried, also when the whole review ends with no answer. weigh(items) is called after
    the proofs and before the score, and may let a confirmed finding through by setting its known."""
    review, rounds, said = cfg.review, [], list(earlier)
    answered = {}  # piece number, 0 for the whole diff -> the reviewers that answered on it, second looks too
    threshold, calibrated = review.threshold, bool(calibration.points(review))
    cut, standing, kept = _Cut(cfg, subject), {}, None

    def end(decision, reason) -> Outcome:
        passes = {digest(cut.pieces[at - 1]): score for at, score in (kept or {}).items()}
        reviewed = {at: part for at, part in standing.items() if cut.pieces}
        good = {at for at, part in reviewed.items()
                if calibration.passes(review, part.score) and not any(item.blocks for item in part.items)}
        passes.update({digest(cut.pieces[at - 1]): reviewed[at].score for at in good})
        # 0 forgets an older pass. It also wins for the same lines elsewhere in a file: both have to pass.
        passes.update({digest(cut.pieces[at - 1]): 0.0 for at in reviewed.keys() - good})
        return Outcome(decision, reason, rounds, cut.total, sorted(kept or {}), passes)

    for number in range(1, cfg.review.max_rounds + 1):
        ask = [peer for peer in order if peer not in run.skipped]

        def missed(tried, number=number) -> None:
            for asked in tried if on_miss else ():
                if asked["outcome"] not in ("answered", jury.SKIPPED):  # a skipped one is in run.skipped
                    on_miss(number, asked)

        while True:  # until somebody answers, or the diff cannot be cut smaller
            if kept is None and cut.pieces:
                kept = cut.kept(subject.passed, review)
                if kept:
                    run.notes.append(f"pieces {_listed(sorted(kept))} of {cut.total} passed with this same diff on an "
                                     "earlier head and were not sent again")
            todo = [at for at in range(1, cut.total + 1) if at not in (kept or {})
                    and (at not in standing or not calibration.passes(review, standing[at].score))]
            spent = [at for at in todo or [0] if not _new(ask, answered, at)]
            if rounds and spent:  # that piece stays under the threshold, so asking about the others changes nothing
                last = rounds[-1].score
                was = (f"merge probability was {calibration.compared(review, last):.2f} (raw score {last:.2f})"
                       if calibrated else f"score was {last:.2f}")
                return end(UNSURE, f"the {was} after round {number - 1} and no other reviewer is left to ask"
                           + (f" about piece {_listed(spent)}" if cut.pieces else ""))
            try:
                parts = _pieces(run, cfg, number, ask, answered, subject, said, cut, todo, prove, missed, weigh) \
                    if cut.pieces else [_whole(run, cfg, number, _new(ask, answered, 0), subject, said, prove, missed,
                                               weigh)]
                break
            except Unanswered:
                was = cut.what()
                # the new pieces hold lines of any old one, so whoever answered on one of those has seen them
                seen = set().union(*answered.values())
                if all(peer in run.skipped or peer in seen for peer in ask) or not cut.smaller():
                    raise
                standing, kept, answered = {}, None, {at: set(seen) for at in range(1, cut.total + 1)}
                run.notes.append(f"no reviewer answered on {was}, so it was cut into {cut.total} pieces of at most "
                                 f"{cut.limit:,} bytes")
        standing.update({part.index: part for part in parts})
        current = Round(number, parts, min([part.score for part in standing.values()] + list((kept or {}).values()))
                        if cut.pieces else None)
        rounds.append(current)
        if on_round:
            on_round(current)
        blocking = [item for item in current.items if item.blocks]
        if blocking:
            proven = sum(item.state == CONFIRMED for item in blocking)
            return end(FAIL, f"{len(blocking)} blocking finding{'' if len(blocking) == 1 else 's'} in round "
                       f"{number}" + (f", {proven} confirmed by a failing test" if proven else ""))
        if calibration.passes(review, current.score):
            said = (f"merge probability of {calibration.compared(review, current.score):.2f} (raw score "
                    f"{current.score:.2f})" if calibrated else f"merge score of {current.score:.2f}")
            return end(PASS, f"no blocking finding and a {said} in round {number}"
                       + (f", the lowest of {cut.total} pieces" if cut.pieces else ""))
        for at, peer in [look for part in parts for look in [(part.index, part.review.reviewer), *part.looks]]:
            answered.setdefault(at, set()).add(peer)
        said += [f"round {number}, {item.reviewer}: {item.label()} "
                 f"({'disproven: ' + item.why if item.state == DISPUTED else LET if item.known else 'open'})"
                 for item in current.items]
    if calibrated:
        return end(UNSURE, f"the merge probability stayed under {threshold} after {len(rounds)} rounds "
                   f"(last: {calibration.told(review, rounds[-1].score)})")
    return end(UNSURE, f"the score stayed under {threshold} after {len(rounds)} rounds")


def _new(ask, answered, at) -> list:
    """Those in ask that have not answered on piece at in an earlier round, in the same order."""
    return [peer for peer in ask if peer not in answered.get(at, ())]


def _listed(numbers) -> str:
    words = [str(number) for number in numbers]
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def _ask(run, cfg, ask, instructions, content, missed, where="") -> reviewing.Review:
    try:
        review = reviewing.ask_review(run, ask, instructions, content, cfg.review.author, where)
        missed(review.tried)
        return review
    except reviewing.ReviewBlocked as stop:
        missed(stop.tried)
        raise Unanswered(str(stop), stop.tried, stop.timed_out) from None


def _items(review, number, piece=0) -> list:
    return [Item(found.severity, found.text or "(the reviewer gave no detail)", found.flagged, review.reviewer, number,
                 piece) for found in review.findings]


def _whole(run, cfg, number, ask, subject, said, prove, missed, weigh=None) -> Part:
    raised = briefing.raised_text(subject.threads, said, subject.threads_cut)
    instructions, content = briefing.build(subject.pr_text, subject.diff, subject.rules, raised, subject.lessons,
                                           subject.flagged)
    review = _ask(run, cfg, ask, instructions, content, missed)
    items = _items(review, number)
    _proofs(items, prove)
    if weigh:
        weigh(items)
    return Part(review, _score(run, cfg, subject, review, items, said), items)


def _pieces(run, cfg, number, ask, answered, subject, said, cut, todo, prove, missed, weigh=None) -> list:
    """Review and score the pieces in todo, up to review.lanes at a time, and return them in piece order.
    No piece goes to a reviewer that answered on it in an earlier round, for a second look either.
    A reviewer that gave no answer on a piece is asked last by the pieces that start after that, so that a
    slow one costs its time limit once per lane and not once per piece. When a lane is blocked, no new piece
    starts, the lanes in flight finish, and the error of the lowest-numbered piece that failed is raised."""
    ask, lock, stop, queue, done, failed = list(ask), threading.Lock(), threading.Event(), iter(todo), {}, {}
    raised, total = briefing.raised_text(subject.threads, said, subject.threads_cut), cut.total

    def heard(tried) -> None:  # on_miss may write to the ledger: one lane at a time
        with lock:
            missed(tried)

    def one(index) -> Part:
        piece = cut.pieces[index - 1]
        instructions, content = briefing.build(subject.pr_text, piece["prefix"] + piece["diff"], subject.rules, raised,
                                               subject.lessons, subject.flagged, cut.files,
                                               briefing.scope_note(index, total))
        with lock:
            order = _new(ask, answered, index)
        review = _ask(run, cfg, order, instructions, content, heard, f"piece {index} of {total}")
        with lock:
            ask.sort(key=[one["peer"] for one in review.tried if one["outcome"] != "answered"].__contains__)
            order = list(ask)
        items, looks = _items(review, number, index), []
        for at, item in enumerate(items, 1):
            if item.severity == "blocking":
                with progress.about(f"piece {index}, finding {at}"):
                    looks += _second_look(run, cfg, order, answered, subject, cut, item, piece, heard)
        _proofs(items, prove, index)
        if weigh:
            with progress.about(f"piece {index}"):
                weigh(items)
        note = f"\n\nThis is piece {index} of {total} ({', '.join(piece['files'])}); the others are scored on their own."
        scored = dataclasses.replace(subject, pr_text=subject.pr_text + note)
        return Part(review, _score(run, cfg, scored, review, items, said), items, index, total, looks)

    def lane() -> None:
        while True:
            with lock:
                index = None if stop.is_set() else next(queue, None)
            if index is None:
                return
            try:
                done[index] = one(index)
            except BaseException as error:  # Unanswered, ReviewBlocked and the rest: raised below, in piece order
                with lock:
                    failed[index] = error
                stop.set()
                return

    lanes = min(cfg.review.lanes, len(todo))
    if lanes <= 1:
        lane()
    else:
        pool = ThreadPoolExecutor(lanes, thread_name_prefix="cmem-push-piece")
        try:
            for running in [pool.submit(lane) for _ in range(lanes)]:
                running.result()
        except BaseException:  # Ctrl-C reaches only this thread: stop what the lanes run, so they end at once
            stop.set()
            proc.halt()
            try:
                pool.shutdown(wait=True, cancel_futures=True)
            finally:
                proc.resume()
            raise
        pool.shutdown(wait=True)
    if failed:
        raise failed[min(failed)]
    return [done[index] for index in todo]


def _proofs(items, prove, index=0) -> None:
    """Put each finding that would block to the proof. One already disputed needs none. With pieces, the
    progress lines name the piece and the finding, because lanes interleave them."""
    blocking = [(at, item) for at, item in enumerate(items, 1) if item.blocks] if prove else []
    for count, (at, item) in enumerate(blocking, 1):
        with progress.about(f"piece {index}, finding {at}" if index else ""):
            progress.say(f"proving blocking finding {count} of {len(blocking)}")
            why = item.why
            prove(item)
        item.why = "; ".join(filter(None, [why, item.why]))


def _second_look(run, cfg, ask, answered, subject, cut, item, piece, missed) -> list:
    """A blocking finding about a file that is only in another piece is asked again there, once, before
    it counts. Seen again, it stands. Not seen, it is disputed. Nobody answering leaves it standing.
    Returns (piece, reviewer) for the look that was had, or nothing."""
    named = [name for name in subject.names if re.search(rf"(?<![\w/.-]){re.escape(name)}(?![\w/-])", item.text)]
    if not named or any(name in piece["files"] for name in named):
        return []
    there = next((at for at, other in enumerate(cut.pieces, 1) if named[0] in other["files"]), None)
    if there is None:
        return []
    other, where = cut.pieces[there - 1], f"piece {there}, where {named[0]} is"
    reported = f"REPORTED FROM ANOTHER PIECE {briefing.DATA}\n- {item.text}\n"
    instructions, content = briefing.build(subject.pr_text, other["prefix"] + other["diff"], subject.rules, reported,
                                           files=cut.files, scope=briefing.scope_note(there, cut.total))
    try:
        review = _ask(run, cfg, _new(ask, answered, there), instructions + SECOND_LOOK, content, missed,
                      f"second look, piece {there} of {cut.total}")
    except reviewing.ReviewBlocked:
        item.why = f"could not be checked against {where}: no reviewer answered"
        return []
    if review.blocking:
        item.why = f"seen again by {review.reviewer} in {where}"
    else:
        item.state, item.why = DISPUTED, f"{review.reviewer} did not find it in {where}"
    return [(there, review.reviewer)]


def _score(run, cfg, subject, review, items, said) -> float:
    """This round's merge score, asked once, after the checks. A finding that was checked and disproven is
    shown as that, with the evidence, and the reviewer's summary, written before the check, is left out:
    it would still speak for the finding. One that goes out as a known finding is shown as that: it is open,
    and it is not one that must be fixed first."""
    disproven = [f"checked and disproven this round, so it is not open: {item.label()}. Evidence: {item.why}"
                 for item in items if item.state == DISPUTED]
    known = [f"{item.text} ({LET})" for item in items if item.known]
    if disproven or known:
        kept = [found for found, item in zip(review.findings, items) if item.state != DISPUTED and not item.known]
        review = dataclasses.replace(review, findings=kept, summary=CHECKED if known else NO_SUMMARY)
    text = reviewing.evidence(subject.pr_text, subject.checks, subject.stat, review, [*said, *disproven, *known])
    score = reviewing.merge_score(run, text, cfg.base or "the base branch")
    if score is None:
        raise reviewing.ReviewBlocked("JEV answered the merge-score question without a number, so there is no score")
    return score
