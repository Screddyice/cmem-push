"""Take stock: where each open PR stands, from the last thing recorded about it.

    imported, notes = triage_stock.imported(repo_root, cfg.triage["import"])
    last = triage_stock.last_rows(slug, imported)            # pr -> the row that counts
    stock = triage_stock.take(last.get(pr), head_sha, pushed_at, comments, author)
    stock.state, stock.judge, stock.approved, stock.why

A row is {"action", "sha", "at", "note", "verdict", "source"}. It comes from this ledger's
pr_actions or from the tab-separated ledger named by triage.import, whichever is newer. The import
is read and never written, and only its PR number, action, SHA and note are kept.
"""
import csv
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import CmemError, records

STATES = ("new", "triaged", "blocked", "held", "approved", "done", "incident")
COLUMNS = ("ts", "pr", "phase", "action", "merge_sha", "pr_author", "coauthors", "note")  # the sweep's order
# What an imported action means here. Issue rows share the number space and are not PR history.
IMPORTED = {"merged": "landed", "closed": "closed", "blocked": "blocked", "skipped": "skipped", "held": "held",
            "siloed": "held", "experimental": "held", "approved": "approved"}
KEEPS = ("finished", "skipped")  # rows that leave the state the row before them gave


@dataclass(frozen=True)
class Stock:
    state: str             # one of STATES
    judge: bool            # whether this run forms a verdict for the PR
    why: str               # one line for the report
    approved: bool = False  # an owner signed it off: protected paths are allowed
    last: dict | None = None


def _when(text) -> datetime | None:
    try:
        found = datetime.fromisoformat(str(text).strip())
    except ValueError:
        return None
    return found if found.tzinfo else found.replace(tzinfo=timezone.utc)


def _after(text, mark) -> bool:
    """True when the time in text is later than the row's. An unreadable time is not later."""
    when, since = _when(text), _when(mark)
    return bool(when and since and when > since)


def _day(row) -> str:
    return str(row.get("at") or "")[:10] or "an unknown day"


def take(last, head_sha, pushed_at, comments, author) -> Stock:
    """The state of one open PR. comments are {"author", "created_at"}; pushed_at is the head commit's date."""
    if last is None:
        return Stock("new", True, "never looked at")
    action, note = last["action"], f": {last['note']}" if last.get("note") else ""
    pushed = head_sha != last["sha"] if last.get("sha") else _after(pushed_at, last.get("at"))
    since = [c for c in comments if _after(c.get("created_at"), last.get("at"))]
    replied = any(str(c.get("author") or "").lower() == str(author or "").lower() for c in since)
    activity = ", ".join(filter(None, ["new commits" if pushed else "",
                                       f"{len(since)} new comment{'s' * (len(since) != 1)}" if since else ""]))
    if action in ("landed", "closed"):
        why = (f"recorded {action} on {_day(last)}" + (f" at {last['sha'][:7]}" if last.get("sha") else "")
               + " but still open: " + ("new commits since, so it is looked at afresh" if pushed else
                                        "same head, so it was reopened or the step did not go through"))
        return Stock("done", pushed, why, last=last)
    if action == "blocked":
        what = " and ".join(filter(None, ["the head moved" if pushed else "",
                                           "the author replied" if replied else ""]))
        why = f"blocked on {_day(last)}{note}; " + (f"{what} since" if what else "nothing new from the author")
        return Stock("blocked", bool(what), why, last=last)
    if action == "held":
        return Stock("held", False, f"held since {_day(last)}{note}; {activity or 'no new activity'}", last=last)
    if action == "approved":
        return Stock("approved", True, f"approved on {_day(last)}{note}", approved=True, last=last)
    if action == "incident":
        return Stock("incident", False, f"open incident from {_day(last)}{note}; stage closes it", last=last)
    if action == "triaged" and not pushed:
        return Stock("triaged", False, f"{last.get('verdict') or 'no verdict'} from {_day(last)} stands: same head",
                     last=last)
    return Stock("new", True, f"last recorded {action} on {_day(last)}" + ("; new commits since" if pushed else ""),
                 last=last)


def imported(root, name) -> tuple[dict[int, dict], list[str]]:
    """The last row per PR in the ledger named by triage.import, and what the report should say about it."""
    if not name:
        return {}, []
    base = Path(root).resolve()
    path = (base / name).resolve()
    if not path.is_relative_to(base):
        raise CmemError(f'"triage.import" points outside the repo: {name}', exit_code=2)
    if not path.is_file():
        return {}, [f"triage.import: {name} not found, so no imported history was read"]
    try:
        with open(path, encoding="utf-8", errors="replace", newline="") as fh:
            lines = [line for line in csv.reader(fh, delimiter="\t", quoting=csv.QUOTE_NONE) if any(line)]
    except OSError as exc:
        raise CmemError(f'"triage.import": cannot read {name} ({exc.strerror})', exit_code=2) from None
    columns = COLUMNS
    if lines and not lines[0][0][:1].isdigit():  # a header row names the columns
        columns, lines = [cell.strip().lower() for cell in lines[0]], lines[1:]
        if not {"pr", "action"} <= set(columns):
            raise CmemError(f'"triage.import": {name} has no "pr" and "action" columns', exit_code=2)
    rows, unknown, bad = {}, set(), 0
    for line in lines:
        cells = dict(zip(columns, (cell.strip() for cell in line)))
        number, action = cells.get("pr", ""), cells.get("action", "").lower()
        if not number.isdigit() or not action:
            bad += 1
        elif IMPORTED.get(action) in KEEPS and int(number) in rows:
            continue
        elif action in IMPORTED:
            sha = cells.get("merge_sha", "")
            rows[int(number)] = {"action": IMPORTED[action], "sha": "" if sha in ("", "-") else sha,
                                 "at": cells.get("ts", ""), "verdict": None,
                                 "note": records.scrub(cells.get("note", "")), "source": name}
        elif not action.startswith("issue-"):
            unknown.add(action)
    notes = [f"triage.import: {name} has actions this tool does not know and left out: {', '.join(sorted(unknown))}"
             ] if unknown else []
    notes += [f"triage.import: {bad} line{'s' * (bad != 1)} of {name} could not be read as a row"] if bad else []
    return rows, notes


def last_rows(slug, imported_rows=None) -> dict[int, dict]:
    """pr -> the newest row that gives it a state, from this ledger and the import together."""
    last = dict(imported_rows or {})
    for row in records.pr_actions(slug):  # oldest first, so the last one seen per PR is the newest
        if row["action"] in KEEPS and row["pr"] in last:
            continue
        ours = {"action": row["action"], "sha": row["sha"], "at": row["created_at"], "note": row["note"],
                "verdict": row["verdict"], "confidence": row["confidence"], "source": "ledger"}
        theirs = (imported_rows or {}).get(row["pr"])
        if theirs is None or theirs["action"] in KEEPS or not _after(theirs["at"], ours["at"]):
            last[row["pr"]] = ours
    return last
