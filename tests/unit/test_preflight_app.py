"""run_preflight with the app engine: real checkouts of both refs, the repo's own commands, real sqlite files."""
import sqlite3

import pytest

from cmem_push import CmemError, preflight
from fakes.preflight_fakes import EMAIL, OPEN, POSTS, ROWS, USERS, app_code, appshop, shop  # noqa: F401

SCHEMA, DATA, CHECKED = "Is the schema right?", "Will the data migrate?", "What was checked"
V3 = app_code(USERS, POSTS, EMAIL) + "SCHEMA_VERSION = 3\n"


def run(shop, **more):
    return preflight.run_preflight(shop.load(), "staging", "main", **more)


def worktrees(shop):
    return shop.repo.git("worktree", "list", "--porcelain").count("worktree ")


def test_a_clean_upgrade_passes_and_leaves_no_checkout_behind(appshop):
    appshop.on("staging", {"app.py": V3})
    report = run(appshop)
    assert report.passed and report.warnings == [], report.blocking
    assert report.sections[SCHEMA].startswith("Yes.") and "version went from 2 to 3" in report.sections[SCHEMA]
    assert report.sections[DATA].startswith("Yes. All 4 rows") and "refuses to open" in report.sections[DATA]
    assert "Database: app" in report.sections[CHECKED] and "seeded" in report.sections[CHECKED]
    assert worktrees(appshop) == 1 and appshop.repo.git("status", "--porcelain") == ""


def test_an_upgrade_that_fails_on_production_rows_blocks(appshop):
    appshop.on("staging", {"app.py": app_code(USERS, POSTS, "CREATE UNIQUE INDEX one ON posts (id / 9)")
                           + "SCHEMA_VERSION = 3\n"})
    report = run(appshop)
    assert not report.passed and "could not open a copy of production's database" in report.blocking[0]
    assert report.sections[DATA].startswith("No.")


def test_a_schema_change_without_a_new_version_blocks(appshop):
    appshop.on("staging", {"app.py": app_code(USERS, POSTS, EMAIL) + "SCHEMA_VERSION = 2\n"})
    assert any("the version in app.py did not go up" in line for line in run(appshop).blocking)


def test_a_step_that_cannot_run_is_blocked_and_the_checkouts_are_still_removed(appshop):
    appshop.config(engine="app", rehearse={"open": "true", "setup": "exit 9"})
    appshop.on("staging", {"app.py": V3})
    with pytest.raises(CmemError, match="setup failed") as stopped:
        run(appshop)
    assert stopped.value.exit_code == 3 and worktrees(appshop) == 1


def test_uncommitted_files_are_not_in_the_checkouts(appshop):
    appshop.on("staging", {"app.py": V3})
    (appshop.path / "app.py").write_text("raise SystemExit('this edit was never committed')")
    assert run(appshop).passed


def test_a_pull_request_behind_production_is_rehearsed_as_the_merge(appshop):
    needs = "import os\nassert os.path.exists('from_main.txt'), 'the checkout is not the merge result'"
    appshop.repo.git("checkout", "-q", "-b", "feature", "main")
    appshop.on("feature", {"app.py": app_code(USERS, POSTS, EMAIL, then=needs) + "SCHEMA_VERSION = 3\n"})
    appshop.on("main", {"from_main.txt": "added after the branch was cut"})
    report = preflight.run_preflight(appshop.load(), "feature", "main", merge=True)
    assert report.passed, report.blocking
    assert worktrees(appshop) == 1


def test_a_snapshot_is_used_when_it_is_on_this_machine_and_said_when_it_is_not(appshop, shop_db):
    appshop.config(engine="app", rehearse={"open": OPEN}, snapshot="/no/such/place.db")
    appshop.on("staging", {"app.py": V3})
    report = run(appshop)
    assert report.passed and report.sections[DATA].startswith("Not known."), "no seed command here, so no rows"
    assert any('"database.snapshot"' in line and "not on this machine" in line for line in report.warnings)
    appshop.config(engine="app", rehearse={"open": OPEN}, snapshot=str(shop_db))
    report = run(appshop)
    assert "5 rows in 2 tables" in report.sections[DATA] and 'a copy of "database.snapshot"' in report.sections[CHECKED]


def test_the_sqlite_engine_treats_a_missing_snapshot_the_same_way(shop):
    shop.config(seed="seed.sql", snapshot="/no/such/place.db")
    shop.on("staging", {"migrations/0003_email.sql": EMAIL})
    report = run(shop)
    assert report.passed and len(report.warnings) == 1 and "not on this machine" in report.warnings[0]
    assert report.sections[DATA].startswith("Yes. All 4 rows"), "the seeded rehearsal still ran"


@pytest.fixture
def shop_db(sandbox):
    conn = sqlite3.connect(sandbox / "real.db", isolation_level=None)
    conn.executescript(USERS + POSTS + ROWS + "INSERT INTO users VALUES (3, 'cy'); PRAGMA user_version = 2;")
    conn.close()
    return sandbox / "real.db"


def test_the_real_database_variables_are_hidden_from_the_repos_commands(appshop, monkeypatch):
    monkeypatch.setenv("PRODUCTION_DATABASE_URL", "/the/real/one.db")
    check = "import os\nassert 'PRODUCTION_DATABASE_URL' not in os.environ, 'a real database is in reach'"
    appshop.on("main", {"app.py": app_code(USERS, POSTS, then=check) + "SCHEMA_VERSION = 2\n"})
    appshop.repo.git("checkout", "-q", "staging")
    appshop.repo.git("merge", "-q", "--no-edit", "main")
    appshop.on("staging", {"app.py": app_code(USERS, POSTS, EMAIL, then=check) + "SCHEMA_VERSION = 3\n"})
    assert run(appshop).passed
