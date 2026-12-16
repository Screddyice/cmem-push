"""One review and one merge score: what review, triage, resolve and eval share.

    run = Run()                                             one per command run
    order = jury.reviewers(author, run)
    review = ask_review(run, order, INSTRUCTIONS, content, author)
    score = merge_score(run, evidence(pr_text, checks, stat, review, earlier))

ask_review tries the reviewers in order. One that is signed out or out of credits is skipped for
the rest of the run, a timeout is recorded as a timeout (jury.ask keeps both in the run), and no
answer from anyone raises ReviewBlocked (exit 3). merge_score asks JEV once and returns the
probability that the change is safe to merge. A JEV that cannot be reached, or that answers
without a number, raises (exit 3): no score is never a failed gate and never a pass. Text that
matches a secret pattern is refused by jury.ask and jev.must_decide before it is sent.
"""
import re
from dataclasses import dataclass

from . import CmemError, jev, jury, progress
from .jury import Run  # noqa: F401  (callers take Run from here)
from .secrets import has_secret  # noqa: F401  (the one secret pattern)

CLIPPED = "\n[clipped to fit]"
INSTRUCTIONS = """You are the adversarial reviewer for a pull request. Your job is to break it, not to
approve it. Look for: logic errors and unhandled edge cases, tests that would still pass if the
change were reverted, failures treated as empty results, hardcoded people, keys or URLs, writes
that touch more than they should, unsafe or edited database migrations, and claims in the PR text
the diff does not back up. Report only problems you can point to in the diff.

Reply with one JSON object and nothing else:
{"verdict": "approve" | "changes_requested", "summary": "<one or two sentences>", "findings": ["..."]}
Start every finding with [blocking] (must be fixed before merge) or [minor], then file:line and
what goes wrong. Any finding, even a minor one, means changes_requested. Use "approve" only with an
empty findings list.

"""
SAFE = {"true": "Tests exist for the change and pass, the red-first proof holds, no blocking finding is open, "
                "and nothing in the evidence suggests data loss, a security hole or a broken build.",
        "false": "A test is missing or failing, a blocking finding is open, the evidence is too thin to tell, "
                 "or something suggests data loss, a security hole or a broken build."}
# A severity label at the start of a finding, allowing a list marker and bold or code marks around it.
_LABEL = re.compile(r"^\s*(?:[-*•]\s+|\d+[.)]\s+)?[*_`]{0,2}\[(blocking|minor)\][*_`]{0,2}[\s:–-]*", re.I)


class ReviewBlocked(CmemError):
    """No review or no score could be had. tried is what each reviewer asked did; timed_out names the
    ones that ran out of time, which a caller can ask again with a smaller piece."""

    def __init__(self, message: str, tried=(), timed_out=()):
        super().__init__(message, exit_code=3)
        self.tried, self.timed_out = list(tried), list(timed_out)


@dataclass(frozen=True)
class Finding:
    severity: str          # blocking or minor
    text: str              # without the label
    flagged: bool = False  # True when the reviewer gave no label; such a finding is filed as minor

    def __str__(self) -> str:
        return self.text if self.flagged else f"[{self.severity}] {self.text}"


@dataclass(frozen=True)
class Review:
    reviewer: str
    model: str | None
    verdict: str
    summary: str
    findings: list[Finding]
    seconds: float
    tried: list[dict]  # one {"peer", "model", "outcome", "reason", "seconds"} per reviewer asked, in order

    @property
    def blocking(self) -> list[Finding]:
        return [finding for finding in self.findings if finding.severity == "blocking"]


def parse_findings(findings) -> list[Finding]:
    """Findings with their severity read from the [blocking] or [minor] label at the start. A finding
    with no label is minor and flagged, so a report can show that its severity was a guess."""
    parsed = []
    for raw in findings:
        raw = str(raw).strip()
        label = _LABEL.match(raw)
        if label:
            parsed.append(Finding(label.group(1).lower(), raw[label.end():].strip()))
        elif raw:
            parsed.append(Finding("minor", raw, flagged=True))
    return parsed


def ask_review(run: Run, reviewers, instructions: str, content: str, author: str, where: str = "") -> Review:
    """The first usable review from reviewers, asked in order. jury.ask refuses text that matches a
    secret pattern, so such a diff reaches no reviewer. where says on the progress line what is being
    reviewed, for example "piece 3 of 101"."""
    reviewers, tried, slow = list(reviewers), [], []
    for peer in reviewers:
        if peer in run.skipped:
            continue  # out for this run: not waited on, not retried
        progress.say(f"asking {peer}" + (f": {where}" if where else ""))
        result = jury.ask(peer, instructions, content, author, run)  # it records a skip or a timeout in run
        answered = isinstance(result, jury.Answer)
        tried.append({"peer": peer, "model": result.model, "outcome": "answered" if answered else result.kind,
                      "reason": "" if answered else result.reason, "seconds": result.seconds})
        if answered:
            return Review(peer, result.model, result.verdict, result.summary, parse_findings(result.findings),
                          result.seconds, tried)
        if result.kind == jury.TIMED_OUT:
            slow.append(peer)
    if not reviewers and not run.skipped:
        raise ReviewBlocked("no reviewer to ask: the jury listed none for this author")
    # jury.reviewers leaves a skipped reviewer out of its list, so the reasons come from the whole run
    with jury.BOOKS:  # another lane may add a skip while this one reads them
        why = [f"{peer}: {reason}" for peer, reason in run.skipped.items()]
    why += [f"{t['peer']}: {t['reason']}" for t in tried if t["outcome"] != jury.SKIPPED]
    every = all(peer in run.skipped for peer in reviewers)
    raise ReviewBlocked(("every reviewer was skipped" if every else "no reviewer answered") + ": " + "; ".join(why),
                        tried, slow)


def evidence(pr_text: str, checks: str, stat: str, review: Review, earlier) -> str:
    """What the scorer reads. Findings are split by severity and the reviewer's verdict word is left
    out: any finding forces that word to changes_requested, so it says nothing about risk and a scorer
    shown it marks down a review that holds only minor findings. Every finding is kept whole; the PR
    text, checks and diff stat are cut when the whole would not fit in what JEV reads."""
    groups = {"blocking": [], "minor": [], "unlabelled": []}
    for finding in review.findings:
        groups["unlabelled" if finding.flagged else finding.severity].append(str(finding))
    tail = (f"An adversarial reviewer ({review.reviewer}) read the diff. Its summary: {review.summary}\n\n"
            f"Blocking findings this round ({len(groups['blocking'])}), each must be fixed before merge:\n"
            + "\n".join(groups["blocking"] or ["none"])
            + f"\n\nMinor findings this round ({len(groups['minor'])}). A minor finding is a suggestion and does "
              "not by itself make a change unsafe to merge:\n" + "\n".join(groups["minor"] or ["none"]))
    if groups["unlabelled"]:
        tail += (f"\n\nFindings the reviewer gave no severity ({len(groups['unlabelled'])}). Judge each on what "
                 "it says:\n" + "\n".join(groups["unlabelled"]))
    if review.verdict != "approve" and not review.findings:  # the jury bridge refuses such an answer
        tail += "\n\nThe reviewer did not sign off on the change and listed no finding. Count that as an open concern."
    tail += ("\n\nFindings from earlier rounds and what was done about each:\n"
             + "\n".join(str(item) for item in earlier or ["none"]))
    frame = "{}\n\nChecks on head:\n{}\n\nDiff stat:\n{}\n\n"
    parts = [str(pr_text or "").strip() or "none", str(checks or "").strip() or "none", str(stat or "").rstrip() or "none"]
    return frame.format(*_fit(parts, jev.TEXT_LIMIT - len(tail) - len(frame.format("", "", "")))) + tail


def _fit(parts: list[str], room: int) -> list[str]:
    """parts cut to one shared length, the longest that lets them fit in room characters together.
    A part already shorter than that is left whole."""
    if sum(map(len, parts)) <= room:
        return parts
    low, high = 0, max(map(len, parts))
    while low < high:
        cap = (low + high + 1) // 2
        low, high = (cap, high) if sum(min(len(part), cap) for part in parts) <= room else (low, cap - 1)
    return [part if len(part) <= low else (part[:max(low - len(CLIPPED), 0)] + CLIPPED)[:low] for part in parts]


def merge_score(run: Run, evidence_text: str, into: str = "staging") -> float:
    """The probability that the change is safe to merge, from one JEV yes/no question. Raises
    (exit 3) when JEV cannot be reached or answers without a number from 0 to 1: no score is
    blocked, never a failed gate and never a pass. Ask once per round, on that round's evidence;
    never again on the same evidence."""
    if len(evidence_text) > jev.TEXT_LIMIT:  # JEV would read a cut text, and the cut could hide a finding
        raise ReviewBlocked(f"the evidence is {len(evidence_text):,} characters and JEV reads {jev.TEXT_LIMIT:,}; "
                            "nothing was sent")
    question = {"type": "noul", "criteria": SAFE, "instructions": f"Is this pull request safe to merge into {into}?"}
    try:
        if jev.would_cut(evidence_text, {"safe_to_merge": question}):  # the byte limit of the request as sent
            raise ReviewBlocked(f"the evidence is {len(evidence_text.encode()):,} bytes and the request to JEV holds "
                                f"{jev.REQUEST_BYTES:,}; nothing was sent")
        result = jev.must_decide(evidence_text, {"safe_to_merge": question})
    except jev.JevError as exc:  # refused means nothing was sent; any other failure may still have been billed
        if exc.answered:  # JEV replied without a number from 0 to 1: the call is counted with what it cost
            run.count_jev(exc.cost)
            raise ReviewBlocked(f"no score: {exc}") from exc
        with jury.BOOKS:
            run.jev_calls += 0 if exc.refused else 1
        raise
    run.count_jev(result["cost"])
    return jev.probability(result["answers"]["safe_to_merge"])
