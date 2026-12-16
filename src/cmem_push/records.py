"""What the commands remember between runs: reviews, findings, PR actions, resolutions, baselines, evals.

Every function takes db=None like ledger.py (None is this channel's ledger). An add_ or start_ write
returns the new row's id (add_findings: a list of ids); set_, put_ and finish_ return nothing. A read
returns dicts, oldest first. Whatever could not be read or written raises
LedgerError: a failed read is never an empty list. People are GitHub logins; an email address is
taken out of free text and refused in a name column.
"""
import contextlib
import json
import math
import re
import sqlite3
from datetime import datetime, timezone

from . import ledger
from .ledger import LedgerError

SEVERITIES = ("blocking", "minor")
OUTCOMES = ("open", "fixed", "dismissed")
ACTIONS = ("triaged", "landed", "closed", "blocked", "held", "approved", "skipped", "finished", "incident")
KINDS = ("merge", "gaps", "instructions")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[^\W\d_]{2,}")  # ends in letters: lodash@4.17.21 is no address
_FINDING = re.compile(r"\s*\[(\w+)\]\s*(.*)", re.S)
_FLAGS = ("verified", "named", "caught", "evidence_match", "false_alarm")
_WHOLE = ("round", "blocking", "minor", "attempt", "noise", "cases", "run_id", "review_id", "finding_id", "eval_run_id")
_NUMBERS = ("seconds", "score", "cost", "confidence", "jev_cost")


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


def scrub(text) -> str:
    """text as the ledger keeps it: any email address replaced. Compare a stored baseline name with this."""
    return _text(text)


def _name(value, what) -> str:
    value = "" if value is None else str(value)
    if _EMAIL.search(value):
        raise LedgerError(f"{what} looks like an email address: the ledger takes a login or a model name")
    return value


def _one_of(value, allowed, what):
    if value not in allowed:
        raise LedgerError(f"unknown {what} {value!r}: use one of {', '.join(allowed)}")
    return value


def _pr(value, optional=False):
    if not (value is None and optional) and (type(value) is not int or value < 1):
        raise LedgerError(f"the PR number must be a whole number above 0, not {value!r}")
    return value


def _strings(value) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError("not a list of names")
    return value


def _dicts(rows, what="row") -> list[dict]:
    """Rows as dicts: 0/1 columns as True/False, failures_json as "failures", reviewers as a list."""
    out = []
    for row in rows:
        item = dict(row)
        item.update({key: bool(item[key]) for key in _FLAGS if item.get(key) is not None})
        try:
            if "failures_json" in item:
                item["failures"] = _strings(json.loads(item.pop("failures_json")))
            if "reviewers" in item:
                item["reviewers"] = _strings(json.loads(item["reviewers"]))
        except ValueError as exc:
            raise LedgerError(f"cannot read the ledger: a {what} is damaged ({exc})") from None
        out.append(item)
    return out


def _where(**equals) -> tuple[str, list]:
    wanted = {column: value for column, value in equals.items() if value is not None}
    return (" WHERE " + " AND ".join(f"{column} = ?" for column in wanted) if wanted else ""), list(wanted.values())


def _numbers(**values) -> None:
    """Refuse what sqlite would keep as given: "fast" or 1.5 in a whole-number column, true as 1, NaN as
    "no value", "no" as a yes. None is left to the table, which knows whether the column may be empty."""
    for column, value in values.items():
        if value is None:
            continue
        if column in _FLAGS and type(value) is not bool:  # "no" would be stored as true
            raise LedgerError(f"{column} must be true or false, not {value!r}")
        if column in _WHOLE and type(value) is not int:
            raise LedgerError(f"{column} must be a whole number, not {value!r}")
        if column in _NUMBERS and (type(value) not in (int, float) or not math.isfinite(value)):
            raise LedgerError(f"{column} must be a number, not {value!r}")


def _insert(conn, table, **values) -> int:
    _numbers(**values)
    for column, value in values.items():  # free text was scrubbed before it got here; what is left is a name
        _name(value if isinstance(value, str) else "", column)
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
    _numbers(review_id=review_id)
    if not conn.execute("SELECT 1 FROM reviews WHERE id = ?", (review_id,)).fetchone():
        raise LedgerError(f"no review {review_id!r} in the ledger")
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
    _numbers(finding_id=finding_id)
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


def add_resolution(repo, pr, sha, kind, attempt=1, diagnoser="", solver="", seconds=0.0, verified=False, reason="",
                   run_id=None, db=None) -> int:
    """One attempt by resolve. pr may be None only when kind is "instructions"."""
    _one_of(kind, KINDS, "kind")
    with _ledger(db, "record the resolution", write=True) as conn:
        return _insert(conn, "resolutions", run_id=run_id, repo=repo, pr=_pr(pr, kind == "instructions"), sha=sha, kind=kind,
                       attempt=attempt, diagnoser=_name(diagnoser, "the diagnoser"), solver=_name(solver, "the solver"),
                       seconds=seconds, verified=verified, reason=_text(reason), created_at=_now())


def resolutions(repo=None, db=None) -> list[dict]:
    where, params = _where(repo=repo)
    with _ledger(db, "read the resolutions") as conn:
        return _dicts(conn.execute(f"SELECT * FROM resolutions{where} ORDER BY id", params))


def put_baseline(repo, sha, command, failures, seconds, db=None) -> None:
    """Keep the names of the tests that fail on this sha with this command. Putting again replaces them,
    and created_at becomes the time of the run now stored. A test id or a command may carry an email
    address (a parametrized case): both are kept scrubbed, so compare a fresh name through scrub()."""
    if not isinstance(failures, (list, tuple)) or not all(isinstance(name, str) for name in failures):
        raise LedgerError("a baseline's failures must be a list of test names")
    _numbers(seconds=seconds)
    repo, sha, command, failures = _name(repo, "repo"), _name(sha, "sha"), _text(command), [_text(name) for name in failures]
    with _ledger(db, "record the baseline", write=True) as conn:
        conn.execute("INSERT INTO baselines (repo, sha, command, failures_json, seconds, created_at) "
                     "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (repo, sha, command) DO UPDATE SET "
                     "failures_json = excluded.failures_json, seconds = excluded.seconds, created_at = excluded.created_at",
                     (repo, sha, command, json.dumps(failures), seconds, _now()))


def get_baseline(repo, sha, command, db=None) -> dict | None:
    """{"failures": [names], "seconds", "created_at", ...}, or None when this sha was never run."""
    with _ledger(db, "read the baseline") as conn:
        rows = _dicts(conn.execute("SELECT * FROM baselines WHERE repo = ? AND sha = ? AND command = ?",
                                   (repo, sha, _text(command))), "baseline")
    return rows[0] if rows else None


def start_eval_run(suite, cases, reviewers, db=None) -> int:
    """cases is how many cases (a number, or the cases themselves); reviewers is a list of names."""
    names = reviewers.split(",") if isinstance(reviewers, str) else reviewers
    if not isinstance(names, (list, tuple)) or not names or not all(isinstance(name, str) for name in names):
        raise LedgerError(f"an eval run needs its reviewers as a list of names, not {reviewers!r}")
    names = [_name(name, "a reviewer").strip() for name in names]
    if not all(names):
        raise LedgerError("a reviewer name is empty")
    with _ledger(db, "start the eval run", write=True) as conn:
        return _insert(conn, "eval_runs", suite=suite, started_at=_now(), reviewers=json.dumps(names),
                       cases=len(cases) if isinstance(cases, (list, tuple)) else cases)


def add_eval_result(eval_run_id, case_id, label, reviewer, category="", model="", verdict="", named=None, caught=None,
                    evidence_match=None, false_alarm=None, noise=0, score=None, seconds=0.0, error="", db=None) -> int:
    """One reviewer's answer on one case. A second answer for the same case and reviewer in a run is refused
    by the table itself: eval_results is UNIQUE (eval_run_id, case_id, reviewer) in 0002_records.sql.

    named is JEV's answer that a finding names the defect. caught, evidence_match and false_alarm stay
    None when they do not apply or the reviewer gave no answer (error says why)."""
    with _ledger(db, "record the eval result", write=True) as conn:
        return _insert(conn, "eval_results", eval_run_id=eval_run_id, case_id=case_id, label=label, category=category,
                       reviewer=_name(reviewer, "the reviewer"), model=_name(model, "the model"),
                       verdict=_name(verdict, "the verdict"), named=named, caught=caught,
                       evidence_match=evidence_match, false_alarm=false_alarm, noise=noise, score=score,
                       seconds=seconds, error=_text(error))


def finish_eval_run(eval_run_id, jev_cost, db=None) -> None:
    """Close the run with its whole JEV cost. A resumed run is finished again and the later call wins."""
    _numbers(eval_run_id=eval_run_id, jev_cost=jev_cost)
    with _ledger(db, "finish the eval run", write=True) as conn:
        done = conn.execute("UPDATE eval_runs SET finished_at = ?, jev_cost = ? WHERE id = ?",
                            (_now(), jev_cost, eval_run_id))
        if done.rowcount != 1:
            raise LedgerError(f"no eval run {eval_run_id!r} in the ledger")


def eval_runs(suite=None, db=None) -> list[dict]:
    where, params = _where(suite=suite)
    with _ledger(db, "read the eval runs") as conn:
        return _dicts(conn.execute(f"SELECT * FROM eval_runs{where} ORDER BY id", params), "eval run")


def eval_results(run_id=None, suite=None, db=None) -> list[dict]:
    """Eval answers with their run's "suite", for one run, one suite, both or everything."""
    _numbers(eval_run_id=run_id)
    where, params = _where(**{"e.eval_run_id": run_id, "r.suite": suite})
    with _ledger(db, "read the eval results") as conn:
        return _dicts(conn.execute("SELECT e.*, r.suite FROM eval_results e JOIN eval_runs r ON r.id = e.eval_run_id"
                                   f"{where} ORDER BY e.id", params))
