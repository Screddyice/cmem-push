import shutil
import sqlite3
import threading
import time
from pathlib import Path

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
    assert ledger.migrate(db) == ["0001_runs", "0002_records"]
    assert ledger.migrate(db) == []
    assert {"runs", "schema_migrations"} <= tables(db)
    with sqlite3.connect(db) as conn:
        rows = conn.execute("SELECT version, name, checksum, applied_at FROM schema_migrations").fetchall()
    assert [row[:2] for row in rows] == [(1, "runs"), (2, "records")]
    assert all(len(row[2]) == 64 and row[3] for row in rows)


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
    (migrations / "0003_note.sql").write_text("ALTER TABLE runs ADD COLUMN note TEXT;\n")
    assert ledger.migrate(db, migrations) == ["0003_note"]
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT command, note FROM runs").fetchall() == [("pr", None)]
        assert conn.execute("SELECT count(*) FROM schema_migrations").fetchone() == (3,)


def test_a_failing_migration_leaves_nothing_behind(tmp_path, migrations):
    db = tmp_path / "ledger.db"
    ledger.migrate(db, migrations)
    (migrations / "0003_bad.sql").write_text("CREATE TABLE half (id INTEGER);\nTHIS IS NOT SQL;\n")
    with pytest.raises(ledger.LedgerError) as caught:
        ledger.migrate(db, migrations)
    assert "0003_bad" in str(caught.value)
    assert "half" not in tables(db)
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT count(*) FROM schema_migrations").fetchone() == (2,)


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


def test_migrations_on_a_new_database_run_in_number_order(tmp_path, migrations):
    (migrations / "0003_note.sql").write_text("ALTER TABLE runs ADD COLUMN note TEXT;\n")
    (migrations / "0010_index.sql").write_text("CREATE INDEX runs_note_idx ON runs (note);\n")
    assert ledger.migrate(tmp_path / "ledger.db", migrations) == ["0001_runs", "0002_records", "0003_note", "0010_index"]


@pytest.mark.parametrize("name", ["note.sql", "2_note.sql", "0002_Note.sql", "0002_it's.sql", "0002_note.sql.sql"])
def test_a_migration_file_with_a_bad_name_is_refused_not_skipped(tmp_path, migrations, name):
    (migrations / name).write_text("CREATE TABLE extra (id INTEGER);\n")
    with pytest.raises(ledger.LedgerError) as caught:
        ledger.migrate(tmp_path / "ledger.db", migrations)
    assert "bad migration file name" in str(caught.value) and "extra" not in tables(tmp_path / "ledger.db")


def test_a_run_recorded_right_after_a_lost_race_is_kept(sandbox, monkeypatch):
    """The failed attempt must be rolled back, or the row that follows sits in a transaction nobody commits."""
    ledger.migrate()
    real, stale = ledger._applied, [True]
    monkeypatch.setattr(ledger, "_applied", lambda conn: {} if stale and stale.pop() else real(conn))
    ledger.record_run("pr", "acme/widget", "feat", "a1", "2026-01-01T00:00:00+00:00", 1, "ok")
    assert not stale and [run["sha"] for run in ledger.recent_runs()] == ["a1"]


def test_a_write_waits_for_another_process_to_finish_its_own(tmp_path):
    db = tmp_path / "ledger.db"
    ledger.migrate(db)
    other = sqlite3.connect(db, isolation_level=None, check_same_thread=False)
    other.execute("BEGIN IMMEDIATE")
    release = threading.Timer(0.5, lambda: other.execute("COMMIT"))
    release.start()
    try:
        started = time.monotonic()
        ledger.record_run("pr", "acme/widget", "feat", "a1", "2026-01-01T00:00:00+00:00", 1, "ok", db=db)
        assert time.monotonic() - started >= 0.3
    finally:
        release.join()
        other.close()
    assert [run["sha"] for run in ledger.recent_runs(db=db)] == ["a1"]


def test_detail_that_is_not_plain_json_is_stored_as_text(tmp_path):
    db = tmp_path / "ledger.db"
    ledger.record_run("pr", "acme/widget", "feat", "a1", "2026-01-01T00:00:00+00:00", 1, "ok",
                      {"worktree": Path("/tmp/wt")}, db=db)
    assert ledger.last("pr", db=db)["detail"] == {"worktree": "/tmp/wt"}


def test_a_ledger_that_cannot_be_read_is_an_error_not_an_empty_history(tmp_path):
    """"No runs" and "could not look" are different answers: status and stage act on the first."""
    db = tmp_path / "ledger.db"
    ledger.record_run("pr", "acme/widget", "feat", "a1", "2026-01-01T00:00:00+00:00", 1, "ok", db=db)
    with sqlite3.connect(db) as conn:
        conn.execute("DROP TABLE runs")
    for call in (lambda: ledger.recent_runs(db=db), lambda: ledger.last("pr", db=db)):
        with pytest.raises(ledger.LedgerError) as caught:
            call()
        assert "cannot read the ledger" in str(caught.value) and caught.value.exit_code == 3
    with pytest.raises(ledger.LedgerError):
        ledger.record_run("pr", "acme/widget", "feat", "a2", "2026-01-01T00:00:00+00:00", 1, "ok", db=db)


def test_a_run_whose_detail_is_damaged_is_a_ledger_error_not_a_crash(tmp_path):
    db = tmp_path / "ledger.db"
    ledger.record_run("pr", "acme/widget", "feat", "a1", "2026-01-01T00:00:00+00:00", 1, "ok", db=db)
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE runs SET detail_json = '{'")
    with pytest.raises(ledger.LedgerError) as caught:
        ledger.recent_runs(db=db)
    assert caught.value.exit_code == 3 and "detail" in str(caught.value)


@pytest.mark.parametrize("statement", ["COMMIT;", "commit transaction;", "ROLLBACK;", "END;", "BEGIN;",
                                       "-- note\n  /* more */ Commit;", "SAVEPOINT s;", "RELEASE s;"])
def test_a_migration_that_ends_or_starts_a_transaction_is_refused_before_anything_runs(tmp_path, statement):
    """Each migration runs inside one transaction with its own record. A COMMIT inside it would split that."""
    folder = tmp_path / "migrations"
    folder.mkdir()
    (folder / "0001_split.sql").write_text(f"CREATE TABLE a (x);\n{statement}\nCREATE TABLE b (x);\n")
    db = tmp_path / "ledger.db"
    with pytest.raises(ledger.LedgerError) as caught:
        ledger.migrate(db, folder)
    assert "transaction" in str(caught.value) and "0001_split" in str(caught.value)
    import sqlite3
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT name FROM sqlite_master WHERE name IN ('a', 'b')").fetchall() == []


def test_a_trigger_body_is_not_mistaken_for_a_transaction(tmp_path):
    folder = tmp_path / "migrations"
    folder.mkdir()
    (folder / "0001_trigger.sql").write_text(
        "CREATE TABLE a (x);\nCREATE TABLE log (x);\n"
        "CREATE TRIGGER note AFTER INSERT ON a\nBEGIN\n  INSERT INTO log VALUES (new.x);\nEND;\n")
    assert ledger.migrate(tmp_path / "ledger.db", folder) == ["0001_trigger"]


@pytest.mark.parametrize("tail", ["COMMIT", "commit  ", "ROLLBACK -- no semicolon\n"])
def test_a_transaction_statement_without_a_semicolon_at_the_end_is_refused_too(tmp_path, tail):
    folder = tmp_path / "migrations"
    folder.mkdir()
    (folder / "0001_tail.sql").write_text(f"CREATE TABLE a (x);\n{tail}")
    with pytest.raises(ledger.LedgerError) as caught:
        ledger.migrate(tmp_path / "ledger.db", folder)
    assert "transaction" in str(caught.value)


def test_a_migrations_folder_that_is_not_there_is_an_error_not_nothing_to_do(tmp_path):
    with pytest.raises(ledger.LedgerError) as caught:
        ledger.migrate(tmp_path / "ledger.db", tmp_path / "no-such-folder")
    assert "no-such-folder" in str(caught.value)


def test_two_migrations_with_one_number_are_named_as_a_duplicate(tmp_path):
    folder = tmp_path / "migrations"
    folder.mkdir()
    (folder / "0001_a.sql").write_text("CREATE TABLE a (x);\n")
    (folder / "0001_b.sql").write_text("CREATE TABLE b (x);\n")
    with pytest.raises(ledger.LedgerError) as caught:
        ledger.migrate(tmp_path / "ledger.db", folder)
    assert "0001" in str(caught.value) and "same number" in str(caught.value)
    import sqlite3
    tables = sqlite3.connect(tmp_path / "ledger.db").execute("SELECT name FROM sqlite_master").fetchall()
    assert ("a",) not in tables, "the first of the two must not be applied before the second is noticed"


def test_every_pending_migration_is_checked_before_any_is_applied(tmp_path):
    folder = tmp_path / "migrations"
    folder.mkdir()
    (folder / "0001_fine.sql").write_text("CREATE TABLE fine (x);\n")
    (folder / "0002_split.sql").write_text("CREATE TABLE later (x);\nCOMMIT;\n")
    with pytest.raises(ledger.LedgerError):
        ledger.migrate(tmp_path / "ledger.db", folder)
    import sqlite3
    tables = sqlite3.connect(tmp_path / "ledger.db").execute("SELECT name FROM sqlite_master").fetchall()
    assert ("fine",) not in tables
