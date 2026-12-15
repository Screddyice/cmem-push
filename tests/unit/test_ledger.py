import shutil
import sqlite3

import pytest

from cmem_push import ledger


@pytest.fixture
def migrations(tmp_path):
    target = tmp_path / "migrations"
    shutil.copytree(ledger.MIGRATIONS, target)
    return target


def tables(db):
    with sqlite3.connect(db) as conn:
        return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def test_path_is_per_channel(sandbox, monkeypatch):
    assert ledger.path() == sandbox / ".cmem-push" / "dev" / "ledger.db"
    monkeypatch.setenv("CMEM_PUSH_CHANNEL", "production")
    assert ledger.path() == sandbox / ".cmem-push" / "production" / "ledger.db"


def test_migrate_twice_is_idempotent(tmp_path):
    db = tmp_path / "deep" / "ledger.db"
    assert ledger.migrate(db) == ["0001_runs"]
    assert ledger.migrate(db) == []
    assert {"runs", "schema_migrations"} <= tables(db)
    with sqlite3.connect(db) as conn:
        rows = conn.execute("SELECT version, name, checksum, applied_at FROM schema_migrations").fetchall()
    assert len(rows) == 1 and rows[0][:2] == (1, "runs") and len(rows[0][2]) == 64 and rows[0][3]


def test_an_edited_migration_is_refused(tmp_path, migrations):
    db = tmp_path / "ledger.db"
    ledger.migrate(db, migrations)
    with open(migrations / "0001_runs.sql", "a") as fh:
        fh.write("-- edited after it ran\n")
    with pytest.raises(ledger.LedgerError) as caught:
        ledger.migrate(db, migrations)
    assert "0001_runs" in str(caught.value) and "changed" in str(caught.value)


def test_an_older_database_is_upgraded_and_keeps_its_rows(tmp_path, migrations):
    db = tmp_path / "ledger.db"
    ledger.migrate(db, migrations)
    ledger.record_run("pr", "acme/widget", "feat", "abc", "2026-01-01T00:00:00+00:00", 5, "ok", db=db)
    (migrations / "0002_note.sql").write_text("ALTER TABLE runs ADD COLUMN note TEXT;\n")
    assert ledger.migrate(db, migrations) == ["0002_note"]
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT command, note FROM runs").fetchall() == [("pr", None)]
        assert conn.execute("SELECT count(*) FROM schema_migrations").fetchone() == (2,)


def test_a_failing_migration_leaves_nothing_behind(tmp_path, migrations):
    db = tmp_path / "ledger.db"
    ledger.migrate(db, migrations)
    (migrations / "0002_bad.sql").write_text("CREATE TABLE half (id INTEGER);\nTHIS IS NOT SQL;\n")
    with pytest.raises(ledger.LedgerError) as caught:
        ledger.migrate(db, migrations)
    assert "0002_bad" in str(caught.value)
    assert "half" not in tables(db)
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT count(*) FROM schema_migrations").fetchone() == (1,)


def test_losing_a_race_to_another_process_is_not_an_error(tmp_path, monkeypatch):
    db = tmp_path / "ledger.db"
    ledger.migrate(db)
    real, stale = ledger._applied, [True]
    # The first look is stale, as if another process applied 0001 right after this one checked.
    monkeypatch.setattr(ledger, "_applied", lambda conn: {} if stale and stale.pop() else real(conn))
    assert ledger.migrate(db) == []


def test_record_and_read_runs(sandbox):
    first = ledger.record_run("pr", "acme/widget", "feat", "a1", "2026-01-01T00:00:00+00:00", 900, "ok",
                              {"pr": 7})
    ledger.record_run("pr", "acme/widget", "feat", "a2", "2026-01-02T00:00:00+00:00", 1200, "failed")
    ledger.record_run("stage", "acme/other", "staging", "b1", "2026-01-03T00:00:00+00:00", 50, "blocked")
    assert ledger.path().exists() and first == 1
    runs = ledger.recent_runs()
    assert [r["sha"] for r in runs] == ["b1", "a2", "a1"]
    assert runs[2] == {"id": 1, "command": "pr", "repo": "acme/widget", "branch": "feat", "sha": "a1",
                       "started_at": "2026-01-01T00:00:00+00:00", "duration_ms": 900, "outcome": "ok",
                       "detail": {"pr": 7}}
    assert [r["sha"] for r in ledger.recent_runs(limit=1)] == ["b1"]
    assert [r["sha"] for r in ledger.recent_runs(command="pr")] == ["a2", "a1"]
    assert [r["sha"] for r in ledger.recent_runs(repo="acme/other")] == ["b1"]
    assert ledger.last("pr")["sha"] == "a2"
    assert ledger.last("pr", "ok")["sha"] == "a1"
    assert ledger.last("pr", repo="acme/other") is None and ledger.last("promote") is None


def test_an_unknown_outcome_is_rejected(sandbox):
    with pytest.raises(ledger.LedgerError):
        ledger.record_run("pr", "acme/widget", "feat", "a1", "2026-01-01T00:00:00+00:00", 1, "passed")
