"""The run ledger: sqlite at CMEM_PUSH_HOME/<channel>/ledger.db, built by numbered migrations."""
import hashlib
import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from . import CmemError, config

MIGRATIONS = Path(__file__).parent / "migrations"
_NAME = re.compile(r"^(\d{4})_([a-z0-9_]+)\.sql$")
_TRACKING = ("CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, "
             "name TEXT NOT NULL, checksum TEXT NOT NULL, applied_at TEXT NOT NULL)")


class LedgerError(CmemError):
    pass


def path() -> Path:
    return config.home() / config.channel() / "ledger.db"


def _connect(db) -> sqlite3.Connection:
    db = Path(db or path())
    try:
        db.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(db, timeout=30, isolation_level=None)
    except (OSError, sqlite3.Error) as exc:
        raise LedgerError(f"cannot open the ledger at {db}: {exc}") from None
    conn.row_factory = sqlite3.Row
    return conn


def _applied(conn) -> dict[int, str]:
    return {row["version"]: row["checksum"] for row in conn.execute("SELECT * FROM schema_migrations")}


def _migrate(conn, folder: Path) -> list[str]:
    done, name = [], "schema_migrations"
    try:
        if not folder.is_dir():  # a wrong path must not read as "nothing left to apply"
            raise LedgerError(f"no migrations folder at {folder}")
        conn.execute(_TRACKING)
        applied, seen, pending = _applied(conn), {}, []
        for file in sorted(folder.glob("*.sql")):  # every file is checked before any is applied
            found, name = _NAME.match(file.name), file.stem
            if not found:
                raise LedgerError(f"bad migration file name: {file.name} (want NNNN_name.sql)")
            version, sql = int(found[1]), file.read_text(encoding="utf-8")
            if version in seen:
                raise LedgerError(f"ledger migrations {seen[version]} and {name} have the same number")
            seen[version] = name
            checksum = hashlib.sha256(sql.encode()).hexdigest()
            was = applied.get(version)
            if was is not None and was != checksum:
                raise LedgerError(f"ledger migration {name} changed after it was applied; "
                                  "add a new migration instead of editing it")
            if was is None:
                _no_transaction_statements(name, sql)
                pending.append((version, name, found[2], sql, checksum))
        for version, name, title, sql, checksum in pending:
            stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
            record = f"INSERT INTO schema_migrations VALUES ({version}, '{title}', '{checksum}', '{stamp}')"
            try:
                conn.executescript(f"BEGIN IMMEDIATE;\n{sql}\n{record};\nCOMMIT;")
                done.append(name)
            except sqlite3.Error:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                if _applied(conn).get(version) != checksum:  # else another process just applied it
                    raise
    except sqlite3.Error as exc:
        raise LedgerError(f"ledger migration {name} failed: {exc}") from None
    return done


def _no_transaction_statements(name: str, sql: str) -> None:
    """A migration runs inside one transaction together with its own record, so that it applies whole
    or not at all. A COMMIT or ROLLBACK of its own would split that, so it is refused before it runs."""
    statement = ""
    for piece in re.split(r"(;)", sql):
        statement += piece
        if piece != ";" or not sqlite3.complete_statement(statement):  # a trigger body holds ; and END
            continue
        bare = re.sub(r"\A(?:\s+|--[^\n]*\n?|/\*.*?\*/)*", "", statement, flags=re.S)
        if re.match(r"(?i)(begin|commit|end|rollback|savepoint|release)\b", bare):
            raise LedgerError(f"ledger migration {name} holds a transaction statement ({bare.split()[0].upper()}); "
                              "each migration already runs inside one transaction")
        statement = ""
    if statement.strip():  # what follows the last semicolon is run too
        _no_transaction_statements(name, statement.rstrip() + "\n;")


def migrate(db=None, migrations=None) -> list[str]:
    """Apply the pending migrations in order and return their names. Running it again does nothing."""
    with closing(_connect(db)) as conn:
        return _migrate(conn, Path(migrations or MIGRATIONS))


def _open(db) -> sqlite3.Connection:
    conn = _connect(db)
    try:
        _migrate(conn, MIGRATIONS)
    except LedgerError:
        conn.close()
        raise
    return conn


def record_run(command, repo, branch, sha, started_at, duration_ms, outcome, detail=None, db=None) -> int:
    """Add one row to runs and return its id. outcome is ok, failed or blocked."""
    row = (command, repo, branch, sha, started_at, duration_ms, outcome, json.dumps(detail or {}, default=str))
    with closing(_open(db)) as conn:
        try:
            return conn.execute("INSERT INTO runs (command, repo, branch, sha, started_at, duration_ms, "
                                "outcome, detail_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", row).lastrowid
        except sqlite3.Error as exc:
            raise LedgerError(f"cannot record the run: {exc}") from None


def recent_runs(limit=20, command=None, repo=None, outcome=None, db=None) -> list[dict]:
    """Newest first. Each run is a dict of the runs columns, with detail_json parsed as "detail"."""
    wanted = {k: v for k, v in (("command", command), ("repo", repo), ("outcome", outcome)) if v is not None}
    where = " WHERE " + " AND ".join(f"{column} = ?" for column in wanted) if wanted else ""
    with closing(_open(db)) as conn:
        try:
            rows = conn.execute(f"SELECT * FROM runs{where} ORDER BY id DESC LIMIT ?",
                                (*wanted.values(), limit)).fetchall()
        except sqlite3.Error as exc:
            raise LedgerError(f"cannot read the ledger: {exc}") from None
    try:
        return [{**{k: row[k] for k in row.keys() if k != "detail_json"}, "detail": json.loads(row["detail_json"])}
                for row in rows]
    except (ValueError, TypeError) as exc:
        raise LedgerError(f"cannot read the ledger: a run's detail is damaged ({exc})") from None


def last(command, outcome=None, repo=None, db=None) -> dict | None:
    """The newest run of command, optionally with that outcome or in that repo."""
    runs = recent_runs(1, command, repo, outcome, db)
    return runs[0] if runs else None
