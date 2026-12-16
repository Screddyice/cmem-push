"""engines/migrations.py: the migration files of a git ref, and how production's set compares with a candidate's."""
import pytest

from cmem_push import CmemError, gitio
from cmem_push.engines import migrations


def commit_all(git_repo, files, message="migrations"):
    for name, content in files.items():
        target = git_repo.path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
    git_repo.git("add", "-A")
    git_repo.git("commit", "-q", "-m", message)
    return git_repo.git("rev-parse", "HEAD")


def test_listing_reads_the_sql_files_of_a_ref_not_of_the_work_tree(git_repo):
    old = commit_all(git_repo, {"db/migrations/0001_users.sql": "CREATE TABLE users (id);\n",
                                "db/migrations/notes.txt": "not a migration", "db/migrations/sub/0009_x.sql": "x",
                                "db/migrations/0000_folder.sql/inside.txt": "a folder is not a migration"})
    new = commit_all(git_repo, {"db/migrations/0002_posts.sql": "CREATE TABLE posts (id);\n"})
    (git_repo.path / "db/migrations/0003_untracked.sql").write_text("CREATE TABLE never_committed (id);")
    assert list(migrations.listing(git_repo.path, old, "db/migrations")) == ["0001_users.sql"]
    assert list(migrations.listing(git_repo.path, new, "db/migrations/")) == ["0001_users.sql", "0002_posts.sql"]
    assert migrations.text(git_repo.path, new, "db/migrations", "0002_posts.sql") == "CREATE TABLE posts (id);"


def test_a_folder_that_is_not_there_is_none_and_one_without_sql_is_empty(git_repo):
    commit_all(git_repo, {"docs/readme.txt": "hello"})
    assert migrations.listing(git_repo.path, "HEAD", "migrations") is None
    assert migrations.listing(git_repo.path, "HEAD", "docs") == {}
    assert migrations.listing(git_repo.path, "HEAD", "README.md") is None, "a file is not a folder"
    assert list(migrations.listing(git_repo.path, "HEAD", ".")) == []
    commit_all(git_repo, {"0001_root.sql": "CREATE TABLE r (id);"})
    assert list(migrations.listing(git_repo.path, "HEAD", ".")) == ["0001_root.sql"]
    assert migrations.text(git_repo.path, "HEAD", ".", "0001_root.sql") == "CREATE TABLE r (id);"


def test_a_ref_that_does_not_exist_is_an_error_not_an_empty_set(git_repo):
    with pytest.raises(gitio.GitError):
        migrations.listing(git_repo.path, "no-such-branch", "migrations")
    with pytest.raises(gitio.GitError, match="option"):
        migrations.listing(git_repo.path, "--output=x", "migrations")


@pytest.mark.parametrize("folder", ["/etc", "../outside", "a/../../b", "-x", ""])
def test_a_folder_outside_the_repo_is_a_config_error(git_repo, folder):
    with pytest.raises(CmemError) as stopped:
        migrations.listing(git_repo.path, "HEAD", folder)
    assert stopped.value.exit_code == 2 and "database.migrations" in str(stopped.value)


def test_new_migrations_after_the_old_ones_are_pending_and_nothing_blocks():
    production = {"0001_a.sql": "aaa", "0002_b.sql": "bbb"}
    found = migrations.compare(production, {**production, "0004_d.sql": "ddd", "0003_c.sql": "ccc"})
    assert (found.blocking, found.warnings) == ([], [])
    assert found.pending == ["0003_c.sql", "0004_d.sql"]
    assert found.production == ["0001_a.sql", "0002_b.sql"] and found.candidate[-1] == "0004_d.sql"


def test_a_migration_production_ran_must_still_be_there_unchanged():
    found = migrations.compare({"0001_a.sql": "aaa", "0002_b.sql": "bbb"}, {"0001_a.sql": "EDITED"})
    assert len(found.blocking) == 2
    assert "0001_a.sql was changed" in found.blocking[0] and "0002_b.sql is on production but not" in found.blocking[1]
    assert found.pending == []


def test_a_new_migration_must_sort_after_what_production_ran():
    found = migrations.compare({"0001_a.sql": "a", "0005_e.sql": "e"}, {"0001_a.sql": "a", "0005_e.sql": "e",
                                                                       "0003_late.sql": "x", "0006_f.sql": "f"})
    assert len(found.blocking) == 1 and "0003_late.sql sorts before 0005_e.sql" in found.blocking[0]
    assert found.pending == ["0003_late.sql", "0006_f.sql"]


def test_numbers_are_read_as_numbers_and_unpadded_names_get_a_warning():
    found = migrations.compare({"9_a.sql": "a"}, {"9_a.sql": "a", "10_b.sql": "b"})
    assert found.blocking == [] and found.pending == ["10_b.sql"]
    assert len(found.warnings) == 1 and "10_b.sql" in found.warnings[0] and "sorts by name" in found.warnings[0]
    named = migrations.compare({"add_users.sql": "a"}, {"add_users.sql": "a", "add_posts.sql": "b"})
    assert "add_posts.sql sorts before add_users.sql" in named.blocking[0], "names without a number sort by name"


def test_the_first_migrations_of_a_repo_are_all_pending():
    found = migrations.compare({}, {"0001_a.sql": "a"})
    assert found.blocking == [] and found.pending == ["0001_a.sql"]
