"""engines/dbfile.py: consistent copies of a sqlite file, its schema as facts, row counts and health."""
import hashlib
import shutil
import sqlite3

import pytest

from cmem_push.engines import dbfile


def make(path, *statements):
    conn = sqlite3.connect(path, isolation_level=None)
    for statement in statements:
        conn.executescript(statement)
    conn.close()
    return path


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def differences(tmp_path, expected, actual, **options):
    folder = tmp_path / f"pair{len(list(tmp_path.iterdir()))}"
    folder.mkdir()
    return dbfile.diff(dbfile.schema(make(folder / "expected.db", *expected)),
                       dbfile.schema(make(folder / "actual.db", *actual)), "a fresh database",
                       "the upgraded database", **options)


def test_a_copy_holds_rows_that_a_raw_file_copy_would_miss(tmp_path):
    source = tmp_path / "live.db"
    writer = sqlite3.connect(source, isolation_level=None)  # stays open, like the app that owns the file
    writer.execute("PRAGMA journal_mode=WAL")
    writer.execute("PRAGMA wal_autocheckpoint=0")
    writer.executescript("CREATE TABLE notes (body TEXT); INSERT INTO notes VALUES ('one'), ('two');")
    raw = shutil.copy(source, tmp_path / "raw.db")  # the main file alone: the rows are still in the log
    with pytest.raises(sqlite3.Error):
        sqlite3.connect(raw).execute("SELECT count(*) FROM notes")
    before = digest(source)
    copied = dbfile.copy(source, tmp_path / "copy.db")
    assert dbfile.row_counts(copied) == {"notes": 2}
    assert digest(source) == before, "the real file must not change"
    writer.close()


def test_a_copy_never_replaces_a_file_and_says_when_the_source_is_not_a_database(tmp_path):
    source = make(tmp_path / "a.db", "CREATE TABLE t (x)")
    taken = tmp_path / "taken.db"
    taken.write_text("mine")
    with pytest.raises(dbfile.DbError, match="already exists"):
        dbfile.copy(source, taken)
    assert taken.read_text() == "mine"
    with pytest.raises(dbfile.DbError, match="no database file"):
        dbfile.copy(tmp_path / "missing.db", tmp_path / "b.db")
    assert not (tmp_path / "missing.db").exists(), "opening read-only must not create the file"
    (tmp_path / "notes.txt").write_text("this is not a database, it is a text file " * 40)
    with pytest.raises(dbfile.DbError, match="notes.txt"):
        dbfile.copy(tmp_path / "notes.txt", tmp_path / "c.db")


def test_a_database_opened_for_reading_cannot_be_changed(tmp_path):
    source = make(tmp_path / "a.db", "CREATE TABLE t (x)")
    with pytest.raises(dbfile.DbError, match="readonly"):
        with dbfile.opened(source) as conn:
            conn.execute("INSERT INTO t VALUES (1)")
    assert dbfile.row_counts(source) == {"t": 0}


def test_an_upgraded_table_reads_the_same_as_a_fresh_one(tmp_path):
    fresh = ["CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, name TEXT NOT NULL,\n  email TEXT)",
             "CREATE INDEX users_email ON users (email)"]
    upgraded = ['CREATE TABLE "users" (id INTEGER PRIMARY KEY, name TEXT NOT NULL)',
                "ALTER TABLE users ADD COLUMN email TEXT", "CREATE INDEX users_email ON users (email)"]
    assert differences(tmp_path, fresh, upgraded) == ([], [])


@pytest.mark.parametrize("fresh, upgraded, said", [
    (["CREATE TABLE t (a, b)"], ["CREATE TABLE t (a)"], "column t.b is in a fresh database but not in the upgraded"),
    (["CREATE TABLE t (a)"], ["CREATE TABLE t (a, b)"], "column t.b is in the upgraded database but not in a fresh"),
    (["CREATE TABLE t (a TEXT)"], ["CREATE TABLE t (a INTEGER)"], "column t.a differs: a fresh database has TEXT, "
                                                                 "the upgraded database has INTEGER"),
    (["CREATE TABLE t (a TEXT NOT NULL DEFAULT 'x')"], ["CREATE TABLE t (a TEXT)"], "NOT NULL DEFAULT 'x'"),
    (["CREATE TABLE t (a)", "CREATE TABLE u (a)"], ["CREATE TABLE t (a)"], "table u is in a fresh database but not"),
    (["CREATE TABLE t (a)"], ["CREATE TABLE t (a)", "CREATE TABLE u (a)"], "table u is in the upgraded database but"),
    (["CREATE TABLE t (a)", "CREATE INDEX i ON t (a)"], ["CREATE TABLE t (a)"], "index i is in a fresh database but"),
    (["CREATE TABLE t (a, b)", "CREATE INDEX i ON t (a)"], ["CREATE TABLE t (a, b)", "CREATE INDEX i ON t (b)"],
     "index i differs"),
    (["CREATE TABLE t (a)", "CREATE TRIGGER g AFTER INSERT ON t BEGIN DELETE FROM t; END"],
     ["CREATE TABLE t (a)"], "trigger g is in a fresh database but"),
    (["CREATE TABLE t (a)", "CREATE VIEW v AS SELECT a FROM t"],
     ["CREATE TABLE t (a)", "CREATE VIEW v AS SELECT a + 1 AS a FROM t"], "view v differs"),
    (["CREATE TABLE p (id INTEGER PRIMARY KEY)", "CREATE TABLE t (p REFERENCES p (id) ON DELETE CASCADE)"],
     ["CREATE TABLE p (id INTEGER PRIMARY KEY)", "CREATE TABLE t (p REFERENCES p (id))"], "table t: foreign keys"),
    (["CREATE TABLE t (a, b, UNIQUE (a, b))"], ["CREATE TABLE t (a, b)"], "table t: unique"),
])
def test_a_real_difference_blocks(tmp_path, fresh, upgraded, said):
    blocking, _ = differences(tmp_path, fresh, upgraded)
    assert len(blocking) == 1 and said in blocking[0], blocking


def test_column_order_and_a_changed_check_are_warnings_not_blocks(tmp_path):
    blocking, warnings = differences(tmp_path, ["CREATE TABLE t (a, b)"], ["CREATE TABLE t (b, a)"])
    assert blocking == [] and len(warnings) == 1 and "different order" in warnings[0]
    blocking, warnings = differences(tmp_path, ["CREATE TABLE c (a CHECK (a > 0))"], ["CREATE TABLE c (a)"])
    assert blocking == [] and len(warnings) == 1 and "CREATE TABLE text differs" in warnings[0]


def test_something_only_the_live_database_has_can_be_a_warning(tmp_path):
    expected, live = ["CREATE TABLE t (a)"], ["CREATE TABLE t (a)", "CREATE TABLE schema_migrations (version)",
                                               "CREATE INDEX extra ON t (a)"]
    blocking, warnings = differences(tmp_path, expected, live, extra_ok=True)
    assert blocking == [] and len(warnings) == 2
    blocking, warnings = differences(tmp_path, live, expected, extra_ok=True)
    assert len(blocking) == 2, "what the migrations define must still be there"


def test_row_counts_and_content_hashes(tmp_path):
    one = make(tmp_path / "one.db", "CREATE TABLE t (a, b); INSERT INTO t VALUES (1, 'x'), (2, 'y')",
               'CREATE TABLE "odd ""name" (a)')
    two = make(tmp_path / "two.db", "CREATE TABLE t (a, b); INSERT INTO t VALUES (2, 'y'), (1, 'x')",
               'CREATE TABLE "odd ""name" (a)')
    assert dbfile.row_counts(one) == {"t": 2, 'odd "name': 0}
    assert dbfile.content_hashes(one) == dbfile.content_hashes(two), "row order is not content"
    make(two, "UPDATE t SET b = 'z' WHERE a = 1")
    assert dbfile.content_hashes(one)["t"] != dbfile.content_hashes(two)["t"]
    assert dbfile.content_hashes(one)['odd "name'] == dbfile.content_hashes(two)['odd "name']


def test_sqlite_own_tables_are_left_out_and_bad_text_is_still_hashed(tmp_path):
    path = make(tmp_path / "a.db", "CREATE TABLE t (id INTEGER PRIMARY KEY AUTOINCREMENT, body TEXT)",
                "INSERT INTO t (body) VALUES (CAST(x'ff' AS TEXT))", "CREATE TABLE sqlitex (a)")
    assert dbfile.row_counts(path) == {"t": 1, "sqlitex": 0}  # sqlite_sequence is sqlite's, sqlitex is not
    assert set(dbfile.schema(path)["tables"]) == {"t", "sqlitex"}
    assert set(dbfile.content_hashes(path)) == {"t", "sqlitex"}


def test_health_names_broken_foreign_keys_and_passes_a_sound_file(tmp_path):
    sound = make(tmp_path / "sound.db", "CREATE TABLE p (id INTEGER PRIMARY KEY)",
                 "CREATE TABLE c (p REFERENCES p (id)); INSERT INTO p VALUES (1); INSERT INTO c VALUES (1)")
    assert dbfile.health(sound) == []
    broken = make(tmp_path / "broken.db", "CREATE TABLE p (id INTEGER PRIMARY KEY)",
                  "CREATE TABLE c (p REFERENCES p (id))", *["INSERT INTO c VALUES (7)"] * 30)
    problems = dbfile.health(broken)
    assert "row 1 of c points at a row that is not in p" in problems[0]
    assert len(problems) == dbfile.LISTED + 1 and problems[-1] == "and 10 more foreign key problems"
    assert len(dbfile.health(broken, limit=None)) == 30, "every problem, for telling new ones from old ones"


def test_user_version_is_read(tmp_path):
    assert dbfile.user_version(make(tmp_path / "v.db", "CREATE TABLE t (a); PRAGMA user_version = 12")) == 12


def test_a_virtual_table_is_compared_by_its_text_and_its_rows_are_counted_in_its_own_tables(tmp_path):
    try:
        path = make(tmp_path / "fts.db", "CREATE VIRTUAL TABLE docs USING fts5(body)", "INSERT INTO docs VALUES ('hi')")
    except sqlite3.OperationalError:
        pytest.skip("this sqlite has no fts5")
    found = dbfile.schema(path)
    assert found["tables"]["docs"]["virtual"] and not found["tables"]["docs"]["columns"]
    counts = dbfile.row_counts(path)
    assert "docs" not in counts and counts["docs_content"] == 1
    other = make(tmp_path / "fts2.db", "CREATE VIRTUAL TABLE docs USING fts5(body, title)")
    blocking, _ = dbfile.diff(found, dbfile.schema(other), "a fresh database", "the upgraded database")
    assert any("table docs differs" in line for line in blocking)
