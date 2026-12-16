"""What earlier reviews of a pull request found, and what became of each finding.

    lines = history.earlier(run, repo, slug, number, sha, diff)

When the pull request has a new head, every finding from an earlier head that is still open is put to
JEV once, ten to a call: does what changed since that review address it? A yes of 0.80 or more marks
the finding fixed in the ledger; anything else leaves it open. The lines that come back, one per
finding with its outcome, go to the next reviewer as already raised and to the scorer as what was
done about earlier findings.
"""
from . import gitio, jev, paths, records
from .secrets import has_secret

FIXED_AT = 0.80
LISTED = 40        # findings listed for the reviewer and the scorer, newest kept
LINE_CHARS = 300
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
    lines = []
    for row in records.reviews(slug, number):
        for f in row["findings"]:
            text = f["text"] if len(f["text"]) <= LINE_CHARS else f["text"][:LINE_CHARS - 3] + "..."
            lines.append(f"head {row['sha'][:7]}, round {row['round']}, {row['reviewer']}: [{f['severity']}] {text} "
                         f"({f['outcome']}{': ' + f['note'][:60] if f['note'] else ''})")
    older = len(lines) - LISTED
    return ([f"({older} older findings are not listed)"] if older > 0 else []) + lines[-LISTED:]


def _decide(run, text, questions) -> dict:
    try:
        result = jev.must_decide(text, questions)
    except jev.JevError as exc:  # refused means nothing was sent; any other failure may still have been billed
        if exc.answered:  # JEV replied, but not with a number for every finding: none of these is called fixed
            run.count_jev(exc.cost)
            run.notes.append(f"{len(questions)} earlier finding{' stays' if len(questions) == 1 else 's stay'} open: {exc}")
            return {}
        run.jev_calls += 0 if exc.refused else 1
        raise
    run.count_jev(result["cost"])
    return result["answers"]
