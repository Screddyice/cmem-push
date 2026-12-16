"""engines/sqlite.py with real databases: production's is copied and rehearsed on, and both live schemas
are compared with what the migrations build."""
import hashlib
import sqlite3

import pytest

from cmem_push import CmemError
from cmem_push.engines import dbfile, sqlite

USERS = ("0001_users.sql", "CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT NOT NULL);")
POSTS = ("0002_posts.sql", "CREATE TABLE posts (id INTEGER PRIMARY KEY, user_id INTEGER REFERENCES users (id), body TEXT);")
EMAIL = ("0003_email.sql", "ALTER TABLE users ADD COLUMN email TEXT;")
TRACKING = "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY); INSERT INTO schema_migrations VALUES (1), (2);"
PEOPLE = "INSERT INTO users VALUES (1, 'ada'), (2, 'bob');"
ROWS = PEOPLE + "INSERT INTO posts VALUES (1, 1, 'hello'), (2, 2, 'hi');"


def live(path, *scripts):
    conn = sqlite3.connect(path, isolation_level=None)
    for script in scripts:
        conn.executescript(script)
    conn.close()
    return path


def rehearse(tmp_path, *pending, **more):
    return sqlite.rehearse(tmp_path / "work", [USERS, POSTS], [USERS, POSTS, *pending], [name for name, _ in pending],
                           **more)


@pytest.mark.parametrize("url, path", [
    ("/var/data/app.db", "/var/data/app.db"), ("sqlite:///var/data/app.db", "/var/data/app.db"),
    ("sqlite:////var/data/app.db", "/var/data/app.db"), ("sqlite:/var/data/app.db", "/var/data/app.db"),
    ("file:/var/data/app.db?mode=ro", "/var/data/app.db"), ("file:///var/data/app.db", "/var/data/app.db"),
    ("sqlite:data/app.db", "/repo/data/app.db"), ("data/app.db", "/repo/data/app.db"), ("file:./app.db", "/repo/app.db"),
])
def test_a_database_url_is_read_as_a_file_path(url, path):
    assert str(sqlite.location(url, "/repo", "PRODUCTION_DATABASE_URL")) == path


def test_a_home_path_is_expanded_and_another_kind_of_database_is_a_config_error(sandbox):
    assert sqlite.location("~/app.db", "/repo", "X") == sandbox / "app.db"
    for url in ("postgres://db.internal/app", "mysql://x/y", "sqlite::memory:", "  "):
        with pytest.raises(CmemError) as stopped:
            sqlite.location(url, "/repo", "PRODUCTION_DATABASE_URL")
        assert stopped.value.exit_code == 2 and "PRODUCTION_DATABASE_URL" in str(stopped.value)
        assert "db.internal" not in str(stopped.value), "a URL can hold a password and is never repeated"


def test_the_rehearsal_runs_on_a_copy_of_the_real_database_which_is_not_touched(tmp_path):
    real = live(tmp_path / "production.db", USERS[1], POSTS[1], TRACKING, ROWS)
    before = hashlib.sha256(real.read_bytes()).hexdigest()
    found = rehearse(tmp_path, EMAIL, source=real, seed="INSERT INTO users VALUES (99, 'seed is not used');")
    assert found.blocking == [] and found.schema_ok is True and found.data_ok is True
    assert "6 rows in 3 tables" in found.data[0], "the real rows, tracking table included, and no seed row"
    assert found.warnings == ["table schema_migrations is in production's live database but not in what "
                              "production's migrations build"], "said once, not again after the upgrade"
    assert "Production's live database has everything its migrations build" in found.schema[1]
    assert hashlib.sha256(real.read_bytes()).hexdigest() == before
    assert "email" not in dbfile.schema(real)["tables"]["users"]["columns"]
    assert dbfile.row_counts(tmp_path / "work" / "production.db")["users"] == 2, \
        "A is one copy taken once, so the counts and the upgrade see the same moment"


def test_real_rows_can_fail_a_migration_that_seed_rows_would_pass(tmp_path):
    real = live(tmp_path / "production.db", USERS[1], POSTS[1], ROWS, "INSERT INTO users VALUES (3, 'ada');")
    unique = ("0003_unique.sql", "CREATE UNIQUE INDEX users_name ON users (name);")
    found = rehearse(tmp_path, unique, source=real)
    assert found.data_ok is False and "0003_unique.sql fails on production's data" in found.blocking[0]


def test_a_live_production_that_lacks_what_its_migrations_build_blocks_once(tmp_path):
    real = live(tmp_path / "production.db", USERS[1], POSTS[1].replace(", body TEXT", ""), PEOPLE)
    found = rehearse(tmp_path, EMAIL, source=real)
    assert found.blocking == ["column posts.body is in what production's migrations build but not in "
                              "production's live database"]
    assert found.schema_ok is False and "differs from what its migrations build" in found.schema[1]


def test_a_hand_made_index_that_shadows_a_migration_is_caught_after_the_upgrade(tmp_path):
    real = live(tmp_path / "production.db", USERS[1], POSTS[1], ROWS, "CREATE INDEX hot ON posts (body);")
    index = ("0003_hot.sql", "CREATE INDEX IF NOT EXISTS hot ON posts (user_id, body);")
    found = rehearse(tmp_path, index, source=real)
    assert len(found.warnings) == 1 and "index hot is in production's live database" in found.warnings[0]
    assert len(found.blocking) == 1 and "index hot differs" in found.blocking[0]
    assert "the upgraded database" in found.blocking[0] and found.schema_ok is False


def test_staging_live_is_compared_with_what_the_candidate_builds(tmp_path):
    same = live(tmp_path / "same.db", USERS[1], POSTS[1], EMAIL[1], TRACKING)
    found = rehearse(tmp_path, EMAIL, seed=ROWS, staging=same)
    assert found.blocking == [] and found.schema_ok is True
    assert found.warnings == ["table schema_migrations is in staging's live database but not in what the "
                              "candidate's migrations build"]
    assert "Staging's live database has everything the candidate's migrations build" in found.schema[-1]
    behind = live(tmp_path / "behind.db", USERS[1], POSTS[1])
    found = rehearse(tmp_path / "2", EMAIL, seed=ROWS, staging=behind)
    assert found.blocking == ["column users.email is in what the candidate's migrations build but not in "
                              "staging's live database"]
    assert found.schema_ok is False and found.data_ok is True


def test_a_live_database_that_cannot_be_read_blocks_the_run(tmp_path):
    with pytest.raises(dbfile.DbError, match="no database file"):
        rehearse(tmp_path, EMAIL, source=tmp_path / "gone.db")
    with pytest.raises(dbfile.DbError, match="no database file"):
        rehearse(tmp_path / "2", EMAIL, staging=tmp_path / "gone.db")


def test_staging_is_not_compared_when_the_candidate_does_not_build_and_the_report_says_so(tmp_path):
    staging = live(tmp_path / "staging.db", USERS[1], POSTS[1])
    found = rehearse(tmp_path, ("0003_typo.sql", "CREATE TABEL x (id);"), staging=staging)
    assert any("staging's live database was not compared" in line for line in found.warnings)
