"""What earlier reviews of a pull request found, and what became of each finding.

    lines = history.earlier(run, repo, slug, number, sha, diff)

When the pull request has a new head, every finding from an earlier head that is still open is put to
JEV once, ten to a call: does what changed since that review address it? A yes of 0.80 or more marks
the finding fixed in the ledger; anything else leaves it open. When one answer of a batch holds no
number, the others are still applied and only the findings without a usable answer stay open. The lines that come back, one per
finding with its outcome, go to the next reviewer as already raised and to the scorer as what was
done about earlier findings.
"""
import os

from . import gitio, jev, paths, records
from .secrets import has_secret

FIXED_AT = 0.80
LISTED = 40         # findings listed for the reviewer and the scorer, newest kept
LIST_CHARS = 15000  # and what they come to together, so the scorer can still read the rest of the evidence
LINE_CHARS = 300    # of one finding, and of the note on what became of it
ADDRESSED = {"true": "The diff changes the code so that the finding no longer applies.",
             "false": "The diff does not address the finding, or does not show whether it does."}
ASK = "Does this diff address the finding below, which an earlier review of the same pull request made?\nFinding: "


def earlier(run, repo, slug, number, sha, diff) -> list[str]:
    """One line per finding of earlier reviews, after checking the open ones against the new head."""
    by_head = {}
    for row in records.reviews(slug, number):
        if row["sha"] != sha:
            by_head.setdefault(row["sha"], []).extend(f for f in row["findings"] if f["outcome"] == "open")
    for old, found in by_head.items():
        if not found:
            continue
        local = gitio.run(repo, "cat-file", "-e", f"{old}^{{commit}}").ok
        text = paths.diff(repo, old, sha) if local else diff  # what changed since that review, when it is known
        if has_secret(text):
            run.notes.append(f"{len(found)} earlier finding{' was' if len(found) == 1 else 's were'} not checked "
                             f"against the new head: what changed since {old[:7]} matches a secret pattern")
            continue
        for at in range(0, len(found), jev.MAX_QUESTIONS):
            batch = found[at:at + jev.MAX_QUESTIONS]
            answers = _decide(run, text, {f"f{f['id']}": {"type": "noul", "criteria": ADDRESSED,
                                                          "instructions": ASK + f["text"]} for f in batch})
            for finding in batch:
                sure = jev.probability(answers.get(f"f{finding['id']}"))
                if sure is not None and sure >= FIXED_AT:
                    records.set_finding_outcome(finding["id"], "fixed", f"addressed by {sha[:12]} (JEV {sure:.2f})")
    return listed(slug, number)


def listed(slug, number, sha=None) -> list[str]:
    """One line per finding in the ledger, of every head or of one: what it is and what became of it."""
    lines = [f"head {row['sha'][:7]}, round {row['round']}, {row['reviewer']}: [{f['severity']}] {_short(f['text'])} "
             f"({f['outcome']}{_note(f)})"
             for row in records.reviews(slug, number) if sha in (None, row["sha"]) for f in row["findings"]]
    kept, size = [], 0
    for line in reversed(lines[-LISTED:]):
        size += len(line)
        if size > LIST_CHARS:
            break
        kept.insert(0, line)
    older = len(lines) - len(kept)
    return ([f"({older} older finding{' is' if older == 1 else 's are'} not listed)"] if older else []) + kept


def settled(slug, number, sha) -> bool:
    """Were there blocking findings on this head, and has each been fixed or dismissed since?"""
    found = [f["outcome"] for row in records.reviews(slug, number) if row["sha"] == sha for f in row["findings"]
             if f["severity"] == "blocking"]
    return bool(found) and "open" not in found


def _note(finding) -> str:
    """What became of the finding. A confirmed one's note is where its test is kept, which is nobody else's business."""
    kept = finding["outcome"] == "open" and os.path.isabs(finding["note"])
    return f": {'confirmed by a failing test' if kept else _short(finding['note'])}" if finding["note"] else ""


def _short(text) -> str:
    return text if len(text) <= LINE_CHARS else text[:LINE_CHARS - 3] + "..."


def _decide(run, text, questions) -> dict:
    try:
        result = jev.must_decide(text, questions)
    except jev.JevError as exc:  # refused means nothing was sent; any other failure may still have been billed
        if exc.answered:  # JEV replied, but not with a number for every finding: those stay open, the rest count
            run.count_jev(exc.cost)
            left = len(questions) - len(exc.usable)
            run.notes.append(f"{left} earlier finding{' stays' if left == 1 else 's stay'} open: {exc}")
            return exc.usable
        run.jev_calls += 0 if exc.refused else 1
        raise
    run.count_jev(result["cost"])
    return result["answers"]
