"""What the commands remember between runs: reviews, their findings and what was done to each PR.

Every function takes db=None like ledger.py (None is this channel's ledger). A write returns the new
row's id. A read returns dicts, oldest first. Whatever could not be read or written raises
LedgerError: a failed read is never an empty list. People are GitHub logins; an email address is
taken out of free text and refused in a name column.
"""
import contextlib
import math
import re
import sqlite3
from datetime import datetime, timezone

from . import ledger
from .ledger import LedgerError

SEVERITIES = ("blocking", "minor")
OUTCOMES = ("open", "fixed", "dismissed")
ACTIONS = ("triaged", "landed", "closed", "blocked", "held", "approved", "skipped", "finished", "incident")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_FINDING = re.compile(r"\s*\[(\w+)\]\s*(.*)", re.S)
_NUMBERS = ("round", "seconds", "blocking", "minor", "score", "cost", "confidence")


@contextlib.contextmanager
def _ledger(db, what, write=False):
    """An open, migrated ledger with foreign keys on. A write is one transaction: all of it or none.
    A read is one too, so an answer built from two queries shows one moment of the ledger."""
    conn = ledger._open(db)
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield conn
        conn.execute("COMMIT")
    except sqlite3.Error as exc:
        raise LedgerError(f"cannot {what}: {exc}") from None
    finally:
        with contextlib.suppress(sqlite3.Error):
            if conn.in_transaction:
                conn.execute("ROLLBACK")
        conn.close()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _text(value) -> str:
    return _EMAIL.sub("[email removed]", "" if value is None else str(value))


def _name(value, what) -> str:
    value = "" if value is None else str(value)
    if _EMAIL.search(value):
        raise LedgerError(f"{what} looks like an email address: the ledger takes a login or a model name")
    return value


def _one_of(value, allowed, what):
    if value not in allowed:
        raise LedgerError(f"unknown {what} {value!r}: use one of {', '.join(allowed)}")
    return value


def _pr(value):
    if type(value) is not int or value < 1:
        raise LedgerError(f"the PR number must be a whole number above 0, not {value!r}")
    return value


def _dicts(rows) -> list[dict]:
    return [dict(row) for row in rows]


def _where(**equals) -> tuple[str, list]:
    wanted = {column: value for column, value in equals.items() if value is not None}
    return (" WHERE " + " AND ".join(f"{column} = ?" for column in wanted) if wanted else ""), list(wanted.values())


def _insert(conn, table, **values) -> int:
    for column in _NUMBERS:  # sqlite would keep "fast" in a number column and turn NaN into "no value"
        value = values.get(column)
        if value is not None and (type(value) not in (int, float) or not math.isfinite(value)):
            raise LedgerError(f"{column} must be a number, not {value!r}")
    marks = ", ".join("?" * len(values))
    return conn.execute(f"INSERT INTO {table} ({', '.join(values)}) VALUES ({marks})", list(values.values())).lastrowid


def _finding(item) -> tuple[str, str]:
    if isinstance(item, str):
        found = _FINDING.fullmatch(item)
        if not found or found[1].lower() not in SEVERITIES:
            raise LedgerError(f"a finding must start with [blocking] or [minor]: {item[:80]!r}")
        severity, text = found[1], found[2]
    elif isinstance(item, dict):
        severity, text = item.get("severity"), item.get("text")
    else:
        try:
            severity, text = item
        except (TypeError, ValueError):
            raise LedgerError(f"a finding is text, a (severity, text) pair or an object, not {item!r}") from None
    text = _text(text).strip()
    if not text:
        raise LedgerError("a finding with empty text cannot be stored")
    return _one_of(severity.lower() if isinstance(severity, str) else severity, SEVERITIES, "severity"), text


def _add_findings(conn, review_id, found) -> list[int]:
    """Store them and count them again on the review, so its two totals never trail its stored findings."""
    ids = [_insert(conn, "findings", review_id=review_id, severity=severity, text=text) for severity, text in found]
    if ids:
        conn.execute("UPDATE reviews SET blocking = (SELECT count(*) FROM findings WHERE review_id = :id AND "
                     "severity = 'blocking'), minor = (SELECT count(*) FROM findings WHERE review_id = :id AND "
                     "severity = 'minor') WHERE id = :id", {"id": review_id})
    return ids


def add_review(repo, pr, sha, reviewer, round=1, model="", routed_by="", seconds=0.0, verdict="", blocking=0,
               minor=0, score=None, cost=0.0, error="", findings=None, run_id=None, db=None) -> int:
    """One review round. With findings (see add_findings; an empty list is "none found") they are stored
    with it and the totals are their count. blocking and minor are used only when findings is None."""
    found = None if findings is None else [_finding(item) for item in findings]
    if found is not None:
        blocking, minor = (sum(severity == level for severity, _ in found) for level in SEVERITIES)
    with _ledger(db, "record the review", write=True) as conn:
        review = _insert(conn, "reviews", run_id=run_id, repo=repo, pr=_pr(pr), sha=sha, round=round,
                         reviewer=_name(reviewer, "the reviewer"), model=_name(model, "the model"),
                         routed_by=_name(routed_by, "routed_by"), seconds=seconds, verdict=_name(verdict, "the verdict"),
                         blocking=blocking, minor=minor, score=score, cost=cost, error=_text(error), created_at=_now())
        _add_findings(conn, review, found or [])
    return review


def add_findings(review_id, findings, db=None) -> list[int]:
    """Store findings for a review and return their ids. Each is "[blocking] text" or "[minor] text",
    a (severity, text) pair, or {"severity", "text"}. They start as open, and the review's blocking and
    minor totals become the count of its stored findings."""
    found = [_finding(item) for item in findings]
    with _ledger(db, "add the findings", write=True) as conn:
        return _add_findings(conn, review_id, found)


def set_finding_outcome(finding_id, outcome, note="", db=None) -> None:
    _one_of(outcome, OUTCOMES, "outcome")
    with _ledger(db, "update the finding", write=True) as conn:
        done = conn.execute("UPDATE findings SET outcome = ?, note = ? WHERE id = ?", (outcome, _text(note), finding_id))
        if done.rowcount != 1:
            raise LedgerError(f"no finding {finding_id!r} in the ledger")


def reviews(repo=None, pr=None, db=None) -> list[dict]:
    """Review rounds, each with its "findings" list. repo and pr narrow it."""
    where, params = _where(repo=repo, pr=None if pr is None else _pr(pr))
    with _ledger(db, "read the reviews") as conn:
        rows = _dicts(conn.execute(f"SELECT * FROM reviews{where} ORDER BY id", params))
        found = _dicts(conn.execute(f"SELECT * FROM findings WHERE review_id IN (SELECT id FROM reviews{where}) "
                                    "ORDER BY id", params))
    for row in rows:
        row["findings"] = [finding for finding in found if finding["review_id"] == row["id"]]
    return rows


def reviews_for(repo, pr, db=None) -> list[dict]:
    return reviews(repo, _pr(pr), db)


def open_findings(repo, pr, db=None) -> list[dict]:
    """Findings on this PR nobody has fixed or dismissed, with the sha, round, reviewer and model that raised each."""
    with _ledger(db, "read the findings") as conn:
        return _dicts(conn.execute(
            "SELECT f.*, r.sha, r.round, r.reviewer, r.model FROM findings f JOIN reviews r ON r.id = f.review_id "
            "WHERE r.repo = ? AND r.pr = ? AND f.outcome = 'open' ORDER BY f.id", (repo, _pr(pr))))


def add_pr_action(repo, pr, sha, action, verdict=None, confidence=None, note="", run_id=None, db=None) -> int:
    _one_of(action, ACTIONS, "action")
    with _ledger(db, "record the PR action", write=True) as conn:
        return _insert(conn, "pr_actions", run_id=run_id, repo=repo, pr=_pr(pr), sha=sha, action=action,
                       verdict=None if verdict is None else _name(verdict, "the verdict"), confidence=confidence,
                       note=_text(note), created_at=_now())


def pr_actions(repo, action=None, db=None) -> list[dict]:
    if action is not None:
        _one_of(action, ACTIONS, "action")
    where, params = _where(repo=repo, action=action)
    with _ledger(db, "read the PR actions") as conn:
        return _dicts(conn.execute(f"SELECT * FROM pr_actions{where} ORDER BY id", params))


def last_pr_action(repo, pr, db=None) -> dict | None:
    """The newest row for this PR, which is the one that counts. None when the PR was never touched."""
    with _ledger(db, "read the PR actions") as conn:
        rows = _dicts(conn.execute("SELECT * FROM pr_actions WHERE repo = ? AND pr = ? ORDER BY id DESC LIMIT 1",
                                   (repo, _pr(pr))))
    return rows[0] if rows else None


def open_incidents(repo, db=None) -> list[dict]:
    """PRs whose newest row is an incident. Any later row for that PR (say approved, with a note) closes it."""
    with _ledger(db, "read the incidents") as conn:
        return _dicts(conn.execute(
            "SELECT * FROM pr_actions a WHERE repo = ? AND action = 'incident' AND id = "
            "(SELECT max(id) FROM pr_actions WHERE repo = a.repo AND pr = a.pr) ORDER BY id", (repo,)))
