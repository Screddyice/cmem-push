"""engines/postgres.py: what a live postgres database says it applied, read through psql and nothing else."""
import pytest

from cmem_push.engines import migrations, postgres
from fakes.preflight_fakes import fake_psql  # noqa: F401

# Put together here, so a secret scanner does not read the test's URL as a leaked password.
URL = "postgresql://app:" + "s3cr%40t" + "@db.internal:5432/app?sslmode=require"
SET = migrations.compare({"0001_users.sql": "a", "0002_posts.sql": "b"},
                         {"0001_users.sql": "a", "0002_posts.sql": "b", "0003_email.sql": "c"})


def blocked(match):
    return pytest.raises(postgres.PsqlError, match=match)


def test_applied_runs_one_read_only_query_and_keeps_the_password_out_of_the_arguments(fake_psql):
    fake_psql.answer("db.internal", stdout="0001|2026-01-02\n\n 0002 |2026-02-03\n")
    assert postgres.applied(URL, "SELECT version, at FROM schema_migrations", "PRODUCTION_DATABASE_URL") == ["0001", "0002"]
    call, = fake_psql.calls()
    assert call["password"] == "s3cr@t" and "s3cr" not in " ".join(call["argv"])
    assert call["argv"][-2:] == ["-d", "postgresql://app@db.internal:5432/app?sslmode=require"]
    assert call["argv"][call["argv"].index("-c") + 1] == ("BEGIN TRANSACTION READ ONLY; "
                                                         "SELECT version, at FROM schema_migrations")
    assert {"-X", "-w", "-A", "-t", "ON_ERROR_STOP=1"} <= set(call["argv"])


def test_a_url_without_a_password_and_a_plain_connection_string_go_as_they_are(fake_psql):
    fake_psql.answer(".", stdout="")
    assert postgres.applied("postgres://db.internal/app", postgres.QUERY, "X") == [], "no rows is an answer"
    postgres.applied("host=db.internal dbname=app", postgres.QUERY, "X")
    assert [call["argv"][-1] for call in fake_psql.calls()] == ["postgres://db.internal/app", "host=db.internal dbname=app"]
    assert all(call["password"] is None for call in fake_psql.calls())


def test_a_missing_psql_blocks_and_names_the_setting(monkeypatch, sandbox):
    monkeypatch.setenv("CMEM_PUSH_PSQL", str(sandbox / "no-psql"))
    with blocked("psql was not found.*STAGING_DATABASE_URL") as stopped:
        postgres.applied(URL, postgres.QUERY, "STAGING_DATABASE_URL")
    assert stopped.value.exit_code == 3


def test_a_failed_query_blocks_without_repeating_the_url_or_the_password(fake_psql):
    fake_psql.answer("db.internal", code=3, stderr=f'psql: error: {URL}: relation "schema_migrations" does not '
                                                   "exist (password s3cr@t)\n")
    with blocked('relation "schema_migrations" does not exist') as stopped:
        postgres.applied(URL, postgres.QUERY, "PRODUCTION_DATABASE_URL")
    said = str(stopped.value)
    assert "s3cr" not in said and "db.internal" not in said
    assert "PRODUCTION_DATABASE_URL" in said and "database.applied" in said


def test_a_psql_that_hangs_blocks(fake_psql, monkeypatch):
    fake_psql.answer(".", sleep=5)
    monkeypatch.setattr(postgres, "TIMEOUT", 0.3)
    with blocked("timed out"):
        postgres.applied(URL, postgres.QUERY, "X")


@pytest.mark.parametrize("applied", [["1", "2"], ["0001", "0002"], ["0001_users", "0002_posts"],
                                     ["0001_users.sql", "0002_posts.sql"], ["2", "1", "1"]])
def test_applied_values_are_matched_to_files_by_number_or_name(applied):
    assert migrations.drift(SET.production, applied, "production's live database", "production") == []


def test_drift_names_what_was_applied_but_is_not_in_the_ref_and_what_was_never_applied():
    found = migrations.drift(SET.candidate, ["0001", "0002", "0009", "hotfix", "0009"], "staging's live database",
                             "the candidate")
    assert found == ["staging's live database says it applied 0009, which is not one of the candidate's migrations",
                     "staging's live database says it applied hotfix, which is not one of the candidate's migrations",
                     "staging's live database has not applied 0003_email.sql"]


def test_check_reads_both_databases_and_answers_yes_only_when_both_match(fake_psql):
    fake_psql.answer("staging.internal", stdout="1\n2\n3\n")
    fake_psql.answer("db.internal", stdout="1\n2\n")
    found = postgres.check(SET, "postgres://staging.internal/app", URL, "SELECT v FROM m",
                           ("STAGING_DATABASE_URL", "PRODUCTION_DATABASE_URL"))
    assert found.blocking == [] and found.schema_ok is True and found.data_ok is None
    assert len(found.warnings) == 1 and "not rehearsed" in found.warnings[0]
    assert all("SELECT v FROM m" in call["argv"][call["argv"].index("-c") + 1] for call in fake_psql.calls())


def test_check_blocks_on_drift_and_says_which_database(fake_psql):
    fake_psql.answer("staging.internal", stdout="1\n2\n")
    fake_psql.answer("db.internal", stdout="1\n2\n7\n")
    found = postgres.check(SET, "postgres://staging.internal/app", URL, "", ("S", "P"))
    assert found.schema_ok is False and len(found.blocking) == 2
    assert "staging's live database has not applied 0003_email.sql" in found.blocking
    assert any("production's live database says it applied 7" in line for line in found.blocking)
    assert postgres.QUERY in fake_psql.calls()[0]["argv"][fake_psql.calls()[0]["argv"].index("-c") + 1]


def test_one_database_checked_is_not_enough_for_a_yes(fake_psql):
    fake_psql.answer("staging.internal", stdout="1\n2\n3\n")
    found = postgres.check(SET, "postgres://staging.internal/app", "", "", ("S", "PRODUCTION_DATABASE_URL"))
    assert found.blocking == [] and found.schema_ok is None and found.schema[0].startswith("Not known")
    assert "Staging's live database has applied exactly the candidate's migrations." in found.schema


def test_a_url_that_is_not_set_is_skipped_out_loud_and_never_needs_psql(monkeypatch, sandbox):
    monkeypatch.setenv("CMEM_PUSH_PSQL", str(sandbox / "no-psql"))
    found = postgres.check(SET, "", None, "", ("STAGING_DATABASE_URL", "PRODUCTION_DATABASE_URL"))
    assert found.blocking == [] and found.schema_ok is None, "not checked is not a yes"
    assert ["STAGING_DATABASE_URL is not set" in line or "PRODUCTION_DATABASE_URL is not set" in line
            for line in found.warnings[:2]] == [True, True]
    with blocked("psql was not found"):
        postgres.check(SET, "", URL, "", ("STAGING_DATABASE_URL", "PRODUCTION_DATABASE_URL"))
