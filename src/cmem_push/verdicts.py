"""The result of reviewing one pull request: its data, its status line, its comment, and publishing them.

    result = Result(number=7, url=..., sha=..., title=..., outcome="pass", reason=..., rounds=[...], ...)
    describe(result)             the commit status description: at most 140 characters, ending "diff:<hash>"
    markdown(result, run)        the one PR comment
    publish(slug, result, body, hosted)

The status is tied to the head it was set on, and the hash in its description stands for the change that
was reviewed (changes.py), so a later run can tell whether a new head carries the same change.
"""
import re
from dataclasses import dataclass, field

from pathlib import Path

from . import calibration, gh, parking
from .secrets import has_secret

CONTEXT = "cmem-push/review"
TEST_CHARS = 4000  # of one failing test shown in the comment
HOSTED = "/devin review"
WORDS = {"pass": "passed", "fail": "failed", "unsure": "not settled"}
_HASH = re.compile(r"(?:^|\s)diff:([0-9a-f]{16})$")


def read_hash(description) -> str | None:
    found = _HASH.search(str(description or "").strip())
    return found[1] if found else None


def blocked(status) -> bool:
    """Did this cmem-push/review status end in a blocking finding? describe() puts those words first, and a
    pull request out of heads is parked with the words "none passed"."""
    said = str(status["description"] or "")
    return status["state"] != "success" and ("blocking finding" in said or parking.was(said) and "none passed" in said)


@dataclass
class Result:
    number: int
    url: str
    sha: str
    title: str
    outcome: str = ""           # pass, fail or unsure once judged
    reason: str = ""
    rounds: list = field(default_factory=list)   # judging.Round
    threshold: float = 0.8
    calibration: list = field(default_factory=list)  # review.calibration: [] compares the raw score
    routed_by: str = ""
    diff_hash: str = ""
    base: str = ""
    mode: str = "full"
    published: bool = False
    commented: bool = False     # advisory mode: the report was posted as one comment, with no status
    already: bool = False       # this head had a status, so nothing was reviewed
    repeat_of: str = ""         # the head whose verdict is told again here, so nothing was reviewed
    again: dict = field(default_factory=dict)  # what remembered.py kept of that verdict
    carried_from: str = ""      # the earlier head whose pass was carried to this one, so nothing was reviewed
    parked: str = ""            # why the pull request is parked now; "" when it is not
    split: list = field(default_factory=list)    # the stack `pr --split` made of it: pull request numbers
    heads: list = field(default_factory=list)    # heads reviewed since it was last parked, this one last
    rules: dict = field(default_factory=dict)    # context.Rules.to_dict()
    lessons: dict = field(default_factory=dict)  # lessons.Lessons.to_dict()
    threads: int = 0
    pieces: int = 0             # how many pieces the diff was reviewed in; 0 when it went whole
    reused: list = field(default_factory=list)   # the pieces kept from an earlier head, by number
    piece_passes: dict = field(default_factory=dict)  # piece digest -> score (0: it did not pass), for a later head
    earlier: list = field(default_factory=list)  # history.earlier(): findings of earlier reviews
    notes: list = field(default_factory=list)
    records: dict = field(default_factory=dict)  # ledger ids written for this pull request

    @property
    def score(self) -> float | None:
        return self.rounds[-1].score if self.rounds else self.again.get("score")

    @property
    def marks(self) -> dict:
        """The settings the score was held against, for calibration.py."""
        return {"threshold": self.threshold, "calibration": self.calibration}

    @property
    def exit_code(self) -> int:
        return 0 if self.outcome == "pass" else 1

    @property
    def state(self) -> str:
        return "success" if self.outcome == "pass" else "failure"

    @property
    def items(self) -> list:
        return [item for current in self.rounds for item in current.items]

    def to_dict(self) -> dict:
        rounds = [{"number": current.number, "score": current.score, "reviews": [
            {"reviewer": part.review.reviewer, "model": part.review.model, "verdict": part.review.verdict,
             "summary": part.review.summary, "seconds": part.review.seconds, "score": part.score,
             "piece": part.index, "of": part.total, "tried": part.review.tried} for part in current.parts]}
            for current in self.rounds]
        return {"pr": self.number, "url": self.url, "sha": self.sha, "title": self.title, "base": self.base,
                "outcome": self.outcome, "reason": self.reason, "score": self.score,
                **calibration.extra(self.marks, self.score), "threshold": self.threshold,
                "routed_by": self.routed_by, "diff_hash": self.diff_hash, "mode": self.mode,
                "published": self.published, "already": self.already, "carried_from": self.carried_from, "repeat_of": self.repeat_of,
                "parked": self.parked, "heads": self.heads, "split": self.split,
                "rounds": rounds, "findings": [item.to_dict() for item in self.items],
                "rules": self.rules, "lessons": self.lessons, "threads": self.threads, "pieces": self.pieces, "reused": self.reused,
                "earlier": self.earlier,
                "notes": self.notes,
                "records": self.records}


def describe(result: Result) -> str:
    """The status description. GitHub keeps 140 characters, so the reason is cut, never the hash."""
    tail = f" diff:{result.diff_hash}"
    said = f"parked: {result.parked}" if result.parked else f"{WORDS.get(result.outcome, result.outcome)}: {result.reason}"
    text = " ".join(said.split())
    room = 140 - len(tail)
    return (text if len(text) <= room else text[:room - 3] + "...") + tail


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def _score(result, raw) -> str:
    if raw is None:
        return "none"
    if not result.calibration:
        return f"{raw:.2f}"
    return f"{raw:.2f} (p {calibration.compared(result.marks, raw):.2f})"


def settled(item) -> str:
    """What came of a finding, to follow its text: why it was disputed, confirmed or not proven, or ""."""
    why = item.why[:1].upper() + item.why[1:]
    return {"disputed": f". Disputed, so it does not block: {item.why}.", "confirmed": f". Confirmed: {item.why}.",
            "unproven": f". No proof was made: {item.why}."}.get(item.state, f". {why}." if why else "")


def _finding(item) -> str:
    where = f"{item.reviewer}, round {item.round}" + (f", piece {item.piece}" if item.piece else "") + (
        f", finding {item.id}" if item.id else "")
    return f"- {item.label()} ({where}){settled(item)}"


def _tests(items) -> list:
    """The failing test kept for each confirmed finding, so the author has it whoever's branch this is."""
    lines = []
    for item in items:
        try:
            text = Path(item.test).read_text(errors="replace") if item.test else ""
        except OSError:
            text = ""
        if text and not has_secret(text):
            name = "/".join(Path(item.test).parts[-2:])
            lines += ["", f"<details><summary>Failing test for finding {item.id} ({name})</summary>", "", "```",
                      text[:TEST_CHARS].rstrip("\n"), "```", "", "</details>"]
    return lines


def markdown(result: Result, run) -> str:
    """The PR comment: reviewers, models, rounds, score, findings, and what was skipped or left out."""
    lines = [f"## cmem-push review: {'parked' if result.parked else WORDS.get(result.outcome, result.outcome)}", "",
             f"Head `{result.sha[:12]}` into `{result.base}`. {result.reason[:1].upper()}{result.reason[1:]}."]
    if result.rounds:
        score = "none" if result.score is None else f"{result.score:.2f}"
        mark = f"(passes at {result.threshold:.2f})"
        if result.calibration and result.score is not None:
            score = (f"{score} raw, probability {calibration.compared(result.marks, result.score):.2f} by "
                     "review.calibration:")
            mark = f"the probability is what is compared with the pass mark {result.threshold:.2f}"
        lines += [f"Merge score {score} {mark}, {_plural(len(result.rounds), 'round')}."
                  + (f" Reviewed in {result.pieces} pieces: the score is the lowest piece score." if result.pieces else ""),
                  "",
                  "| Round | Reviewer | Model | Routed by | Score | Blocking | Minor | Seconds |",
                  "|---|---|---|---|---|---|---|---|"]
        for current in result.rounds:
            for part in current.parts:
                blocking = sum(item.severity == "blocking" for item in part.items)
                where = f"{current.number}" + (f", piece {part.index} of {part.total}" if part.total else "")
                lines.append(f"| {where} | {part.review.reviewer} | {part.review.model or 'default'} | "
                             f"{result.routed_by} | {_score(result, part.score)} | "
                             f"{blocking} | {len(part.items) - blocking} | {part.review.seconds:g} |")
        lines += ["", "### Findings", ""]
        ordered = sorted(result.items, key=lambda item: 0 if item.blocks else 2 if item.state == "disputed" else 1)
        lines += [_finding(item) for item in ordered] or ["No findings."]
        lines += _tests(ordered)
    if result.earlier:
        lines += ["", "### Earlier findings", "", *(f"- {line}" for line in result.earlier)]
    if result.parked:
        lines += parking.section(result)
    if result.carried_from or result.repeat_of:  # nothing was reviewed, so there is nothing a review used
        lines += ["", *(f"- {note}" for note in [*result.notes, *run.notes]), f"- Diff:{result.diff_hash}."]
        return ("\n".join(lines) + "\n").replace(str(Path.home()), "~")
    lines += ["", "### What the review used", ""]
    files = [entry["path"] for entry in result.rules.get("files", [])]
    skipped = [f"{entry['path']} ({entry['why']})" for entry in result.rules.get("skipped", [])]
    lines.append((f"- Repo rules read from `{result.base}`: {', '.join(files)}." if files else
                  f"- No repo rule files were found on `{result.base}`.")
                 + (f" Skipped: {'; '.join(skipped)}." if skipped else ""))
    given = [item["id"] for item in result.lessons.get("items", [])]
    down, left_out = result.lessons.get("down", []), result.lessons.get("left_out", 0)
    lines.append("- Past lessons given to the reviewer: " + (", ".join(given) if given else "none") + "."
                 + (f" Could not be asked: {'; '.join(down)}." if down else "")
                 + (f" {left_out} left out by the sensitivity filter." if left_out else ""))
    if result.threads:
        lines.append(f"- {_plural(result.threads, 'review thread')} already on the PR "
                     f"{'was' if result.threads == 1 else 'were'} given to the reviewer.")
    if run.skipped:
        lines.append("- Skipped this run: " + "; ".join(f"{peer} ({why})" for peer, why in run.skipped.items()) + ".")
    if run.timed_out:
        lines.append(f"- Timed out: {', '.join(run.timed_out)}.")
    lines += [f"- {note}" for note in [*result.notes, *run.notes]]
    lines.append(f"- JEV: {_plural(run.jev_calls, 'call')}, ${run.jev_cost:.4f}. Reviewed diff:{result.diff_hash}.")
    return ("\n".join(lines) + "\n").replace(str(Path.home()), "~")  # a comment is public: no local folder names


def publish(slug, result: Result, body: str, hosted: bool) -> None:
    """Set the cmem-push/review status on the head, post the one comment, and ask for the hosted review."""
    gh.set_status(slug, result.sha, CONTEXT, result.state, describe(result))
    gh.pr_comment(slug, result.number, body)
    if hosted:
        gh.pr_comment(slug, result.number, HOSTED)
    result.published = True
