"""preflight.run_preflight: what promote calls. Real git repos and real sqlite files; no network."""
import sqlite3

import pytest

from cmem_push import CmemError, preflight
from cmem_push.report import Report
from fakes.preflight_fakes import EMAIL, POSTS, ROWS, USERS, fake_psql, shop  # noqa: F401

SCHEMA, DATA, RISKS, CHECKED = "Is the schema right?", "Will the data migrate?", "What could fail?", "What was checked"


def run(shop, **more):
    return preflight.run_preflight(shop.load(), "staging", "main", **more)


def test_a_clean_upgrade_passes_and_answers_the_three_questions(shop):
    shop.on("staging", {"migrations/0003_email.sql": EMAIL})
    report = run(shop)
    assert isinstance(report, Report) and report.passed and report.blocking == [] and report.warnings == []
    assert list(report.sections) == [CHECKED, SCHEMA, DATA, RISKS]
    assert report.sections[SCHEMA].startswith("Yes.") and report.sections[DATA].startswith("Yes. All 4 rows")
    assert "0003_email.sql" in report.sections[CHECKED] and "sqlite" in report.sections[CHECKED]
    assert report.sections[RISKS].startswith("Nothing was found") and "0003_email.sql" in report.sections[RISKS]
    assert "**Result: PASSED**" in report.to_markdown()
    assert report.sections[RISKS] == ("Nothing was found that blocks promotion or needs a look.\n\n- Promotion runs "
                                      "1 new migration on production: 0003_email.sql.")


def test_the_same_commit_on_both_sides_passes_with_nothing_to_check(shop):
    report = preflight.run_preflight(shop.load(), "main", "main")
    assert report.passed and "same commit" in report.sections[CHECKED] and list(report.sections) == [CHECKED]


def test_a_ref_git_does_not_know_is_blocked(shop):
    with pytest.raises(CmemError) as stopped:
        preflight.run_preflight(shop.load(), "no-such-branch", "main")
    assert stopped.value.exit_code == 3


def test_a_changed_migration_fails_the_set_and_shows_in_the_schema(shop):
    shop.on("staging", {"migrations/0002_posts.sql": POSTS.replace("body TEXT", "body TEXT, title TEXT")})
    report = run(shop)
    assert not report.passed and report.sections[SCHEMA].startswith("No.")
    assert any("0002_posts.sql was changed after production ran it" in line for line in report.blocking)
    assert any("posts.title" in line for line in report.blocking), "the rehearsal shows what the edit does"
    assert "2 things block" in report.sections[RISKS]


def test_a_migration_that_fails_on_the_seed_rows_blocks_and_the_data_answer_is_no(shop):
    shop.on("staging", {"migrations/0003_unique.sql": "CREATE UNIQUE INDEX one_post ON posts (id / 9);"})
    report = run(shop)
    assert not report.passed and report.sections[DATA].startswith("No.")
    assert "0003_unique.sql fails on production's data" in report.blocking[0]


def test_data_checks_names_tables_that_may_lose_rows(shop):
    shop.on("staging", {"migrations/0003_cleanup.sql": "DELETE FROM posts WHERE id = 2;"})
    assert any("table posts had 2 rows" in line for line in run(shop).blocking)
    shop.config(seed="seed.sql", data_checks=["posts"])
    assert run(shop).passed


def test_the_seed_comes_from_production_and_a_missing_seed_file_is_a_config_error(shop):
    shop.on("staging", {"migrations/0003_email.sql": EMAIL, "seed.sql": "INSERT INTO users VALUES (1, 'a', 'a@b.c');"})
    assert run(shop).passed, "staging's seed fits staging's schema; production's is the one that loads into A"
    shop.config(seed="no/such.sql")
    with pytest.raises(CmemError, match='"database.seed"') as stopped:
        run(shop)
    assert stopped.value.exit_code == 2


def test_no_seed_says_the_data_question_is_open(shop):
    shop.config()
    shop.on("staging", {"migrations/0003_email.sql": EMAIL})
    report = run(shop)
    assert report.passed and report.sections[DATA].startswith("Not known.")
    assert any("empty tables" in line for line in report.warnings)


def test_a_repo_with_no_migrations_passes_and_says_nothing_was_checked(shop):
    shop.on("main", {"migrations/0001_users.sql": None, "migrations/0002_posts.sql": None})
    shop.repo.git("checkout", "-q", "staging")
    shop.repo.git("merge", "-q", "main")
    shop.on("staging", {"notes.txt": "a change with no database in it"})
    report = run(shop)
    assert report.passed and len(report.warnings) == 1 and '"database.migrations"' in report.warnings[0]
    assert report.sections[SCHEMA].startswith("Not checked.")
    shop.config(migrations="")
    report = run(shop)
    assert report.passed and report.warnings == [] and "no database" in report.sections[SCHEMA]


def test_a_migrations_folder_that_vanished_from_the_candidate_blocks(shop):
    shop.on("staging", {"migrations/0001_users.sql": None, "migrations/0002_posts.sql": None})
    report = run(shop)
    assert not report.passed and report.sections[SCHEMA] == "No. The candidate has no migrations folder."
    assert report.blocking == ["the migrations folder is on production but not on the candidate. Migrations that "
                               "have run are never removed."]


def test_a_migration_set_problem_answers_no_even_when_the_rehearsal_finds_the_same_schema(shop):
    shop.on("staging", {"migrations/0000_first.sql": "CREATE TABLE early (id INTEGER PRIMARY KEY);"})
    report = run(shop)
    assert len(report.blocking) == 1 and "0000_first.sql sorts before" in report.blocking[0]
    assert report.sections[SCHEMA].startswith("No. The migration set has 1 problem")


def test_first_migrations_are_all_pending(shop):
    shop.config(migrations="db")
    shop.on("staging", {"db/0001_users.sql": USERS})
    report = run(shop)
    assert report.passed and "0 on production, 1 pending (0001_users.sql)" in report.sections[CHECKED]


def test_a_new_setting_in_env_example_is_a_warning_that_names_it(shop):
    shop.on("staging", {".env.example": "API_URL=\nexport TOKEN=\nNEW_KEY=abc\nBARE_NAME\n#OLD=1\n"})
    report = run(shop)
    assert report.passed
    assert report.warnings == ["production's .env.example does not declare BARE_NAME, NEW_KEY. Set them in "
                               "production before promoting."]
    assert "BARE_NAME, NEW_KEY" in report.sections[RISKS] and "1 warning" in report.sections[RISKS]


def test_a_staging_that_cannot_be_fast_forwarded_blocks_and_checks_nothing_else(shop):
    shop.on("main", {"hotfix.txt": "x"})
    report = run(shop)
    assert not report.passed and "cannot be fast-forwarded" in report.blocking[0] and list(report.sections) == [CHECKED]


def test_with_merge_a_branch_behind_production_is_checked_as_the_merge_result(shop):
    shop.repo.git("checkout", "-q", "-b", "feature", "main")
    shop.on("feature", {"migrations/0003_email.sql": EMAIL})
    shop.on("main", {"migrations/0003_tags.sql": "CREATE TABLE tags (id INTEGER PRIMARY KEY);"})
    report = preflight.run_preflight(shop.load(), "feature", "main", merge=True)
    assert "merged into" in report.sections[CHECKED]
    assert not any("is on production but not on the candidate" in line for line in report.blocking), \
        "production's newer migration is not counted as removed by a branch that never had it"
    assert any("0003_email.sql sorts before 0003_tags.sql" in line for line in report.blocking), \
        "but the merge result is where the real ordering problem shows"
    shop.on("feature", {"migrations/0003_tags.sql": "CREATE TABLE tags (name TEXT);"})
    report = preflight.run_preflight(shop.load(), "feature", "main", merge=True)
    assert not report.passed and "does not merge into" in report.blocking[0] and list(report.sections) == [CHECKED]


def test_the_real_production_database_is_copied_and_staging_live_is_compared(shop, sandbox, monkeypatch):
    def live(name, *scripts):
        conn = sqlite3.connect(sandbox / name, isolation_level=None)
        for script in scripts:
            conn.executescript(script)
        conn.close()
        return str(sandbox / name)

    shop.on("staging", {"migrations/0003_unique.sql": "CREATE UNIQUE INDEX users_name ON users (name);"})
    assert run(shop).passed, "the seed has no two users with one name"
    monkeypatch.setenv("PRODUCTION_DATABASE_URL", "sqlite:///" + live(
        "prod.db", USERS, POSTS, ROWS, "INSERT INTO users VALUES (3, 'ada');"))
    monkeypatch.setenv("STAGING_DATABASE_URL", live("staging.db", USERS, POSTS))
    report = run(shop)
    assert any("0003_unique.sql fails on production's data" in line for line in report.blocking)
    assert any("index users_name is in what the candidate's migrations build but not in staging's live database"
               in line for line in report.blocking)
    assert "production's (PRODUCTION_DATABASE_URL) and staging's (STAGING_DATABASE_URL)" in report.sections[CHECKED]
    monkeypatch.delenv("PRODUCTION_DATABASE_URL")
    monkeypatch.delenv("STAGING_DATABASE_URL")
    shop.config(seed="seed.sql", snapshot=live("snap.db", USERS, POSTS, ROWS, "INSERT INTO users VALUES (3, 'ada');"))
    report = run(shop)
    assert any("0003_unique.sql fails" in line for line in report.blocking), '"database.snapshot" is the same copy'
    assert 'production\'s ("database.snapshot")' in report.sections[CHECKED]


def test_applied_migrations_in_a_live_sqlite_database_are_checked_when_a_query_is_given(shop, sandbox, monkeypatch):
    conn = sqlite3.connect(sandbox / "prod.db", isolation_level=None)
    conn.executescript(USERS + POSTS + "CREATE TABLE schema_migrations (version); INSERT INTO schema_migrations "
                       "VALUES ('0001'), ('0007');")
    conn.close()
    monkeypatch.setenv("PRODUCTION_DATABASE_URL", str(sandbox / "prod.db"))
    shop.config(applied="SELECT version FROM schema_migrations")
    shop.on("staging", {"migrations/0003_email.sql": EMAIL})
    report = run(shop)
    assert "production's live database says it applied 0007, which is not one of production's migrations" in report.blocking
    assert "production's live database has not applied 0002_posts.sql" in report.blocking
    for engine in ("sqlite", "postgres"):
        shop.config(applied=7, engine=engine)
        with pytest.raises(CmemError, match="must be a string") as stopped:
            run(shop)
        assert stopped.value.exit_code == 2
    shop.config(applied="SELECT version FROM no_such_table")
    with pytest.raises(CmemError, match="database.applied") as stopped:
        run(shop)
    assert stopped.value.exit_code == 3


def test_postgres_compares_the_set_from_git_and_reads_live_drift_through_psql(shop, fake_psql, monkeypatch):
    shop.config(engine="postgres")
    shop.on("staging", {"migrations/0003_email.sql": EMAIL})
    report = run(shop)
    assert report.passed and fake_psql.calls() == [], "no URL, no psql"
    assert report.sections[SCHEMA].startswith("Not known.") and report.sections[DATA].startswith("Not known.")
    assert sum("is not set" in line for line in report.warnings) == 2
    monkeypatch.setenv("PRODUCTION_DATABASE_URL", "postgres://db.internal/app")
    fake_psql.answer("db.internal", stdout="1\n")
    report = run(shop)
    assert "production's live database has not applied 0002_posts.sql" in report.blocking
    shop.on("staging", {"migrations/0001_users.sql": USERS + " -- edited"})
    assert any("0001_users.sql was changed" in line for line in run(shop).blocking)


def test_steps_are_timed_through_the_callable_the_command_passes(shop):
    names = []

    class Step:
        def __init__(self, name):
            names.append(name)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    shop.on("staging", {"migrations/0003_email.sql": EMAIL})
    run(shop, step=Step)
    assert names == ["migration set", "database", "settings"]


def test_a_ref_that_git_would_read_as_an_option_is_refused(shop):
    for refs in (("--upload-pack=x", "main"), ("staging", "-q"), ("", "main")):
        with pytest.raises(CmemError, match="not a name") as stopped:
            preflight.run_preflight(shop.load(), *refs)
        assert stopped.value.exit_code == 3


def test_a_file_git_cannot_read_is_an_error_not_a_missing_file(shop, monkeypatch):
    shop.on("staging", {"migrations/0003_email.sql": EMAIL, ".env.example": "API_URL=\nTOKEN=\nNEW=\n"})
    real = preflight.gitio.git

    def broken(repo, *args):
        if args[0] == "cat-file" and args[-1].endswith(":.env.example"):
            raise preflight.gitio.GitError("git cat-file failed: object file is corrupt")
        return real(repo, *args)

    monkeypatch.setattr(preflight.gitio, "git", broken)
    with pytest.raises(CmemError, match="corrupt"):
        run(shop)
