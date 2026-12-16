"""The copy of the production database promote keeps before it changes anything."""
import sqlite3
import stat
from contextlib import closing

import pytest

from cmem_push import CmemError, backup, config

# Put together here, so a secret scanner does not read the test's URL as a leaked password.
PASSWORD = "not-a-real-" + "password"
LIVE_URL = "postgres://user:" + PASSWORD + "@db/prod"

SLUG = "acme/widget"


@pytest.fixture
def real(tmp_path):
    """A database in write-ahead mode whose newest row is still only in the log, with its writer connected."""
    path = tmp_path / "prod.db"
    with closing(sqlite3.connect(path, isolation_level=None)) as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("CREATE TABLE notes (text)")
        conn.execute("INSERT INTO notes VALUES ('kept')")
        yield path


def test_a_backup_holds_what_was_committed_and_only_this_user_can_read_it(real):
    made = backup.make(real, SLUG, "20260102-030405-abc")
    assert made == config.home() / "dev" / "backups" / "acme__widget" / "20260102-030405-abc.db"
    with closing(sqlite3.connect(made)) as conn:
        assert conn.execute("SELECT text FROM notes").fetchall() == [("kept",)]
    assert stat.S_IMODE(made.stat().st_mode) == 0o600


def test_an_older_backup_is_never_written_over(real):
    made = backup.make(real, SLUG, "one")
    with pytest.raises(CmemError, match="cannot write the backup .*File exists. Nothing was changed"):
        backup.make(real, SLUG, "one")
    assert made.stat().st_size > 0


def test_a_file_that_is_no_database_stops_the_promotion_and_leaves_no_half_backup(tmp_path):
    junk = tmp_path / "junk.db"
    junk.write_text("not a database, and long enough for sqlite to notice\n" * 40)
    with pytest.raises(CmemError, match="could not be backed up: file is not a database. Nothing was changed") as caught:
        backup.make(junk, SLUG, "one")
    assert caught.value.exit_code == 3 and list(backup.folder(SLUG).iterdir()) == []


def test_the_database_is_the_one_the_setting_names(git_repo, real, monkeypatch):
    cfg = config.load(git_repo.path)
    monkeypatch.delenv("PRODUCTION_DATABASE_URL", raising=False)
    assert backup.database(cfg) is None
    for url in (str(real), f"sqlite:{real}", f"sqlite://{real}", f"file:{real}?mode=ro"):
        monkeypatch.setenv("PRODUCTION_DATABASE_URL", url)
        assert backup.database(cfg) == real, url
    (git_repo.path / "data.db").write_text("")
    monkeypatch.setenv("PRODUCTION_DATABASE_URL", "sqlite:data.db")
    assert backup.database(cfg) == git_repo.path / "data.db", "a relative path is inside the repo"
    cfg["database"]["engine"] = "postgres"
    monkeypatch.setenv("PRODUCTION_DATABASE_URL", LIVE_URL)
    assert backup.database(cfg) is None, "only sqlite is backed up here"


def test_a_setting_that_names_no_file_here_is_blocked_and_one_that_is_no_path_is_a_config_error(git_repo, monkeypatch):
    cfg = config.load(git_repo.path)
    monkeypatch.setenv("PRODUCTION_DATABASE_URL", "/nowhere/prod.db")
    with pytest.raises(CmemError, match="is not on this machine, so it cannot be backed up") as caught:
        backup.database(cfg)
    assert caught.value.exit_code == 3
    monkeypatch.setenv("PRODUCTION_DATABASE_URL", LIVE_URL)
    with pytest.raises(CmemError, match="PRODUCTION_DATABASE_URL must be the path of a sqlite file") as caught:
        backup.database(cfg)
    assert caught.value.exit_code == 2 and PASSWORD not in str(caught.value)
