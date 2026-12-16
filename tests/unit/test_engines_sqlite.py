"""engines/sqlite.py: the pending migrations run on a copy of production's database, then the result is
compared with a database built fresh from the candidate's migrations."""
import pytest

from cmem_push.engines import dbfile, sqlite

USERS = ("0001_users.sql", "CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT NOT NULL);")
POSTS = ("0002_posts.sql", "CREATE TABLE posts (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users (id),"
                           " body TEXT);")
SEED = ("INSERT INTO users VALUES (1, 'ada'), (2, 'bob');"
        "INSERT INTO posts VALUES (1, 1, 'hello'), (2, 2, 'hi'), (3, 2, 'hi');")


def rehearse(tmp_path, *pending, seed=SEED, production=(USERS, POSTS), **more):
    candidate = [*production, *pending]
    return sqlite.rehearse(tmp_path, list(production), candidate, [name for name, _ in pending], seed=seed, **more)


def test_a_clean_upgrade_answers_yes_twice(tmp_path):
    found = rehearse(tmp_path, ("0003_email.sql", "ALTER TABLE users ADD COLUMN email TEXT;"),
                     ("0004_index.sql", "CREATE INDEX posts_user ON posts (user_id);"))
    assert (found.blocking, found.warnings) == ([], [])
    assert found.schema_ok is True and found.data_ok is True
    assert "2 pending migrations" in found.schema[0] and "5 rows in 2 tables" in found.data[0]
    assert "email" in dbfile.schema(tmp_path / "upgraded.db")["tables"]["users"]["columns"]
    assert dbfile.row_counts(tmp_path / "production.db") == {"users": 2, "posts": 3}, "A is left as it was"


def test_a_migration_that_cannot_run_on_rows_that_exist_blocks(tmp_path):
    found = rehearse(tmp_path, ("0003_unique.sql", "CREATE UNIQUE INDEX posts_body ON posts (body);"))
    assert found.data_ok is False and len(found.blocking) == 1
    assert "0003_unique.sql fails on production's data" in found.blocking[0] and "UNIQUE" in found.blocking[0]
    assert found.schema_ok is None, "nothing to compare: the upgrade did not finish"
    assert rehearse(tmp_path / "empty", ("0003_unique.sql", "CREATE UNIQUE INDEX posts_body ON posts (body);"),
                    seed="").blocking == [], "the same migration passes on empty tables, which is why rows matter"


def test_foreign_keys_are_on_while_the_pending_migrations_run(tmp_path):
    found = rehearse(tmp_path, ("0003_orphan.sql", "INSERT INTO posts VALUES (9, 404, 'nobody wrote this');"))
    assert found.data_ok is False and "FOREIGN KEY" in found.blocking[0]
    assert len(found.blocking) == 1 and "0003_orphan.sql does not run" in found.blocking[0], \
        "the fresh build enforces them for the same migrations, so it fails the same way"


def test_lost_rows_block_unless_the_table_is_named_in_data_checks(tmp_path):
    cleanup = ("0003_cleanup.sql", "DELETE FROM posts WHERE body = 'hi';")
    found = rehearse(tmp_path, cleanup)
    assert found.data_ok is False and found.schema_ok is True
    assert found.blocking == ["table posts had 3 rows before the upgrade and has 1 after. If that is meant, name "
                              'the table in "database.data_checks".']
    allowed = rehearse(tmp_path / "allowed", cleanup, allow=["posts"])
    assert allowed.blocking == [] and allowed.data_ok is True
    assert any("posts went from 3 rows to 1" in line and "data_checks" in line for line in allowed.data)


def test_a_dropped_table_loses_its_rows_but_an_empty_one_may_go(tmp_path):
    production = (USERS, POSTS, ("0003_drafts.sql", "CREATE TABLE drafts (body TEXT);"))
    found = rehearse(tmp_path, ("0004_drop.sql", "DROP TABLE posts; DROP TABLE drafts;"), production=production)
    assert found.blocking == ["table posts had 3 rows before the upgrade and is gone after. If that is meant, name "
                              'the table in "database.data_checks".']


def test_broken_foreign_keys_block_when_new_and_warn_when_production_already_had_them(tmp_path):
    seed = SEED + "INSERT INTO posts VALUES (7, 99, 'orphan from long ago');"
    old = rehearse(tmp_path, ("0003_email.sql", "ALTER TABLE users ADD COLUMN email TEXT;"), seed=seed)
    assert old.blocking == [] and old.data_ok is True
    assert len(old.warnings) == 1 and "already in production's data" in old.warnings[0] and "posts" in old.warnings[0]
    data = ("0003_data.sql", "INSERT INTO posts VALUES (5, 77, 'put there by an old migration');")
    built = rehearse(tmp_path / "built", production=(USERS, POSTS, data), seed="")
    assert built.blocking == [] and "already in production's data" in built.warnings[0], \
        "A is built the way production was: foreign keys come on only for the upgrade"
    rebuilt = ("0003_rebuild.sql", "PRAGMA foreign_keys = OFF; DELETE FROM users WHERE id = 2;")
    new = rehearse(tmp_path / "new", rebuilt, allow=["users"])
    assert new.data_ok is False and len(new.blocking) == 2
    assert all("points at a row that is not in users" in line for line in new.blocking)


def test_a_migration_that_fails_everywhere_is_reported_once(tmp_path):
    found = rehearse(tmp_path, ("0003_typo.sql", "CREATE TABEL broken (id);"), ("0004_never.sql", "CREATE TABLE n (id);"))
    assert len(found.blocking) == 1 and "0003_typo.sql does not run" in found.blocking[0]
    assert found.schema_ok is False and found.data_ok is False
    assert "n" not in dbfile.schema(tmp_path / "upgraded.db")["tables"], "nothing runs after a failure"


def test_an_edited_migration_shows_as_a_schema_difference(tmp_path):
    edited = ("0002_posts.sql", POSTS[1].replace("body TEXT", "body TEXT, title TEXT"))
    found = sqlite.rehearse(tmp_path, [USERS, POSTS], [USERS, edited], [], seed=SEED)
    assert found.schema_ok is False
    assert found.blocking == ["column posts.title is in a fresh database but not in the upgraded database"]
    assert "no migrations are pending" in found.data[0].lower() and found.data_ok is True
    swapped = sqlite.rehearse(tmp_path / "order", [("0001_t.sql", "CREATE TABLE t (a, b);")],
                              [("0001_t.sql", "CREATE TABLE t (b, a);")], [])
    assert swapped.blocking == [] and "different order" in swapped.warnings[0]


def test_empty_tables_prove_nothing_about_data_and_the_report_says_so(tmp_path):
    found = rehearse(tmp_path, ("0003_email.sql", "ALTER TABLE users ADD COLUMN email TEXT;"), seed="")
    assert found.blocking == [] and found.schema_ok is True and found.data_ok is None
    assert len(found.warnings) == 1 and "empty tables" in found.warnings[0] and "database.seed" in found.warnings[0]


def test_a_rehearsal_that_cannot_start_is_blocked_not_failed(tmp_path):
    with pytest.raises(dbfile.DbError, match="0001_users.sql does not run on an empty database"):
        sqlite.rehearse(tmp_path, [("0001_users.sql", "CREATE TABLE")], [("0001_users.sql", "CREATE TABLE")], [])
    with pytest.raises(dbfile.DbError, match="seed data does not load"):
        rehearse(tmp_path / "seed", seed="INSERT INTO no_such_table VALUES (1);")


def test_a_migration_cannot_reach_another_file_or_leave_a_transaction_open(tmp_path):
    other = tmp_path / "other.db"
    found = rehearse(tmp_path / "attach", ("0003_attach.sql", f"ATTACH DATABASE '{other}' AS other; "
                                                             "CREATE TABLE other.stolen (x);"))
    assert not other.exists() and "attaches another database file" in found.blocking[0]
    found = rehearse(tmp_path / "open", ("0003_open.sql", "BEGIN; CREATE TABLE half (id);"))
    assert "leaves a transaction open" in found.blocking[0]
