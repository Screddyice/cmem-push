"""engines/app.py: migrations that are code. Two folders stand in for the two checkouts; each holds its
own app.py, and the real commands run against real sqlite files."""
import sqlite3
import sys

import pytest

from cmem_push import CmemError
from cmem_push.engines import app, dbfile
from fakes.preflight_fakes import EMAIL, OPEN, POSTS, ROWS, SEED, USERS, app_code

V1 = (USERS, POSTS)


@pytest.fixture
def sides(tmp_path):
    """sides(old_code, new_code, **rehearse) writes the two checkouts and runs the rehearsal."""
    def run(old, new, seed=ROWS, commands=None, **more):
        for name, code in (("old", old), ("new", new)):
            folder = tmp_path / name
            folder.mkdir(exist_ok=True)
            (folder / "app.py").write_text(code)
            (folder / "seed.sql").write_text(seed)
        commands = {"setup": "", "open": OPEN, "seed": SEED if seed else "", **(commands or {})}
        work = tmp_path / f"work{len(list(tmp_path.glob('work*')))}"
        return app.rehearse(work, tmp_path / "old", tmp_path / "new", commands, **more)
    run.path = tmp_path
    return run


def test_a_clean_upgrade_answers_yes_twice_and_leaves_a_alone(sides):
    found = sides(app_code(*V1), app_code(*V1, EMAIL))
    assert (found.blocking, found.warnings) == ([], [])
    assert found.schema_ok is True and found.data_ok is True
    assert found.schema[0].startswith("Yes.") and "4 rows in 2 tables" in found.data[0]
    work = sides.path / "work0"
    assert dbfile.user_version(work / "production.db") == 2 and dbfile.user_version(work / "upgraded.db") == 3
    assert "email" in dbfile.schema(work / "upgraded.db")["tables"]["users"]["columns"]
    assert "email" not in dbfile.schema(work / "production.db")["tables"]["users"]["columns"]


def test_an_upgrade_that_exits_non_zero_blocks_with_what_it_said(sides):
    unique = "CREATE UNIQUE INDEX one_name ON users (name)"
    found = sides(app_code(*V1), app_code(*V1, unique), seed=ROWS + "INSERT INTO users VALUES (3, 'ada');")
    assert found.data_ok is False and found.schema_ok is None and len(found.blocking) == 1
    assert "could not open a copy of production's database" in found.blocking[0] and "UNIQUE" in found.blocking[0]
    assert sides(app_code(*V1), app_code(*V1, unique)).blocking == [], "the same code passes on rows without the clash"


def test_code_that_cannot_make_a_fresh_database_is_reported_once(sides):
    found = sides(app_code(*V1), app_code(*V1, "CREATE TABEL typo (id)"))
    assert len(found.blocking) == 1 and "cannot open a database at all" in found.blocking[0]
    assert found.schema_ok is False and found.data_ok is False


def test_an_upgrade_path_that_ends_somewhere_else_than_a_fresh_install_blocks(sides):
    fresh_only = "import sys\nif at == 0: db.execute('CREATE INDEX posts_user ON posts (user_id)')"
    found = sides(app_code(*V1), app_code(*V1, then=fresh_only))
    assert found.schema_ok is False
    assert found.blocking == ["index posts_user is in a fresh database but not in the upgraded database"]
    found = sides(app_code(*V1), app_code(*V1, then="if at != 0: db.execute('CREATE TABLE leftover (x)')"))
    assert found.blocking == ["table leftover is in the upgraded database but not in a fresh database"], \
        "without a real database to explain it, something only the upgraded copy has blocks too"


def test_lost_rows_block_unless_allowed_and_a_lower_user_version_blocks(sides):
    cleanup = "DELETE FROM posts WHERE id = 2"
    found = sides(app_code(*V1), app_code(*V1, cleanup))
    assert found.data_ok is False and "table posts had 2 rows before the upgrade and has 1 after" in found.blocking[0]
    assert sides(app_code(*V1), app_code(*V1, cleanup), allow=["posts"]).blocking == []
    found = sides(app_code(*V1), app_code(*V1, then="db.execute('PRAGMA user_version = 1')"))
    assert found.blocking == ["the upgrade left user_version at 1, below the 2 production's database had"]


def test_new_foreign_key_damage_blocks_and_old_damage_is_a_warning(sides):
    orphan = "INSERT INTO posts VALUES (9, 404, 'nobody wrote this')"
    found = sides(app_code(*V1), app_code(*V1, orphan))
    assert found.data_ok is False and "points at a row that is not in users" in found.blocking[0]
    found = sides(app_code(*V1), app_code(*V1, EMAIL), seed=ROWS + orphan + ";")
    assert found.blocking == [] and "already in production's data" in found.warnings[0]


def test_a_snapshot_is_copied_read_only_and_used_instead_of_the_seed(sides):
    real = sides.path / "real.db"
    conn = sqlite3.connect(real, isolation_level=None)
    conn.executescript(USERS + POSTS + ROWS + "INSERT INTO users VALUES (3, 'cy'); CREATE TABLE legacy (x); "
                       "PRAGMA user_version = 2;")
    conn.close()
    before = real.read_bytes()
    found = sides(app_code(*V1), app_code(*V1, EMAIL), seed="", snapshot=real)
    assert found.blocking == [] and "5 rows in 3 tables" in found.data[0] and real.read_bytes() == before
    assert found.warnings == ["table legacy is in the upgraded database but not in a fresh database"]
    same = app_code(*V1) + "SCHEMA_VERSION = 7\n"
    found = sides(same, same, seed="", snapshot=real, version={"file": "app.py", "pattern": r"SCHEMA_VERSION = (\d+)"})
    assert found.blocking == [], "the schema change is judged between two fresh databases, not against the copy"


def test_no_rows_means_the_data_question_stays_open(sides):
    found = sides(app_code(*V1), app_code(*V1, EMAIL), seed="")
    assert found.blocking == [] and found.schema_ok is True and found.data_ok is None
    assert "empty tables" in found.warnings[0] and "database.rehearse.seed" in found.warnings[0]


def test_setup_runs_once_in_each_checkout_before_anything_opens(sides):
    marker = f'"{sys.executable}" -c "open(\'setup-ran\', \'a\').write(\'x\')"'
    code = app_code(*V1, then="import os\nassert os.path.exists('setup-ran'), 'setup did not run here'")
    assert sides(code, code, commands={"setup": marker}).blocking == []
    assert [(sides.path / name / "setup-ran").read_text() for name in ("old", "new")] == ["x", "x"]


@pytest.mark.parametrize("commands, said", [
    ({"setup": "exit 7"}, "setup failed in production's checkout"),
    ({"seed": "echo no rows today >&2; exit 2"}, "the seed command failed.*no rows today"),
    ({"open": "true"}, "left no database"),
])
def test_a_step_that_cannot_run_is_blocked_not_failed(sides, commands, said):
    with pytest.raises(CmemError, match=said) as stopped:
        sides(app_code(*V1), app_code(*V1), commands=commands)
    assert stopped.value.exit_code == 3


def test_production_code_that_cannot_open_its_own_database_is_blocked(sides):
    with pytest.raises(CmemError, match="production's code could not create its database") as stopped:
        sides("raise SystemExit('boom')", app_code(*V1))
    assert stopped.value.exit_code == 3


def test_candidate_code_that_makes_no_database_is_blocked(sides):
    with pytest.raises(CmemError, match="the candidate's code exited 0 but left no database") as stopped:
        sides(app_code(*V1), "pass")
    assert stopped.value.exit_code == 3


def test_a_command_that_hangs_is_blocked_and_output_with_a_secret_is_withheld(sides, monkeypatch):
    monkeypatch.setattr(app, "OPEN_TIMEOUT", 2)
    with pytest.raises(CmemError, match="copy of production's database timed out after 2 seconds") as stopped:
        sides(app_code(*V1), "import time\ntime.sleep(30)")
    assert stopped.value.exit_code == 3, "a hang is a check that could not run, not a failed upgrade"
    monkeypatch.undo()
    leak = "import sys\nsys.exit('token ghp_' + 'a' * 36)"
    found = sides(app_code(*V1), leak)
    assert "ghp_" not in found.blocking[0] and "withheld" in found.blocking[0]


# The downgrade guard: what happens when the old code opens the upgraded database.

def test_old_code_that_refuses_the_upgraded_database_passes_the_guard(sides):
    found = sides(app_code(*V1), app_code(*V1, EMAIL))
    assert found.blocking == [] and found.warnings == []
    assert any("refuses to open the upgraded database" in line for line in found.data)


def test_old_code_that_opens_it_and_keeps_every_row_passes_the_guard(sides):
    found = sides(app_code(*V1, refuse_newer=False), app_code(*V1, EMAIL))
    assert found.blocking == [] and found.warnings == []
    assert any("opens the upgraded database and every table keeps its rows" in line for line in found.data)


def test_old_code_that_opens_it_and_loses_rows_blocks(sides):
    tidy = "db.execute('DELETE FROM posts WHERE user_id NOT IN (SELECT id FROM users WHERE id < 2)')"
    found = sides(app_code(*V1, refuse_newer=False, then=tidy), app_code(*V1, EMAIL), seed=ROWS)
    assert found.data_ok is False
    assert found.blocking == ["production's code opens the upgraded database and loses rows: table posts had 2 "
                              "rows and has 1 after. An older build would damage a newer database."]
    work = sorted(sides.path.glob("work*"))[-1]
    assert dbfile.row_counts(work / "upgraded.db")["posts"] == 2, "the guard works on its own copy"


def test_old_code_that_rewrites_rows_without_losing_any_is_a_warning(sides):
    shout = "db.execute('UPDATE users SET name = upper(name)')"
    found = sides(app_code(*V1, refuse_newer=False, then=shout), app_code(*V1, EMAIL))
    assert found.blocking == [] and found.data_ok is True
    assert found.warnings == ["production's code opens the upgraded database and changes the content of table "
                              "users, though no rows are lost"]


def test_the_guard_does_not_run_after_a_failed_upgrade_and_a_hang_in_it_is_blocked(sides, monkeypatch):
    found = sides(app_code(*V1), app_code(*V1, "CREATE TABEL typo (id)"))
    assert not any("upgraded database" in line for line in found.data + found.warnings)
    slow = "import time\nif at > 2: time.sleep(30)"
    monkeypatch.setattr(app, "OPEN_TIMEOUT", 3)
    with pytest.raises(CmemError, match="production's code opening the upgraded database timed out") as stopped:
        sides(app_code(*V1, refuse_newer=False, then=slow), app_code(*V1, EMAIL))
    assert stopped.value.exit_code == 3


# The version check: a schema change needs a higher version number.

def versioned(sides, old_number, new_number, new_code=None, pattern=r"SCHEMA_VERSION = (\d+)", **more):
    def code(number, steps):
        return app_code(*steps) + ("" if number is None else f"SCHEMA_VERSION = {number}\n")
    return sides(code(old_number, V1), new_code or code(new_number, (*V1, EMAIL)),
                 version={"file": "app.py", "pattern": pattern}, **more)


def test_a_schema_change_with_a_higher_version_passes(sides):
    found = versioned(sides, 7, 8)
    assert found.blocking == [] and any("version went from 7 to 8" in line for line in found.schema)


@pytest.mark.parametrize("new_number", [7, 6])
def test_a_schema_change_without_a_higher_version_blocks(sides, new_number):
    found = versioned(sides, 7, new_number)
    assert found.schema_ok is False
    assert found.blocking == [f"the schema changed but the version in app.py did not go up: it is {new_number} on the "
                              "candidate and 7 on production"]


def test_no_schema_change_needs_no_new_version_and_a_first_version_counts_as_higher(sides):
    same = app_code(*V1) + "SCHEMA_VERSION = 7\n# a comment is the only change\n"
    assert versioned(sides, 7, 7, new_code=same).blocking == []
    assert versioned(sides, None, 1).blocking == [], "production had no version yet"


def test_a_version_that_cannot_be_read_on_the_candidate_is_blocked(sides):
    for new_code, said in ((app_code(*V1, EMAIL), "does not match"),
                           (app_code(*V1, EMAIL) + "SCHEMA_VERSION = 8\n", None)):
        if said is None:
            with pytest.raises(CmemError, match="is not in the candidate's checkout") as stopped:
                sides(app_code(*V1), new_code, version={"file": "no/such.py", "pattern": r"(\d+)"})
        else:
            with pytest.raises(CmemError, match=said) as stopped:
                versioned(sides, 7, None, new_code=new_code)
        assert stopped.value.exit_code == 3
    with pytest.raises(CmemError, match="must stay inside the repo") as stopped:
        sides(app_code(*V1), app_code(*V1, EMAIL), version={"file": "../app.py", "pattern": r"(\d+)"})
    assert stopped.value.exit_code == 2
    with pytest.raises(CmemError, match="whole number") as stopped:
        versioned(sides, 7, 8, pattern=r"SCHEMA_(VERSION)")
    assert stopped.value.exit_code == 2


def test_rehearsal_commands_do_not_see_the_variables_that_name_real_databases(sides, monkeypatch):
    monkeypatch.setenv("PRODUCTION_DATABASE_URL", "/the/real/one.db")
    monkeypatch.setenv("STAGING_DATABASE_URL", "/the/staging/one.db")
    check = ("import os\nassert not [n for n in os.environ if n.endswith('_DATABASE_URL')], 'a real database is in "
             "reach'\nassert os.environ['HOME']")
    code = app_code(*V1, then=check)
    with pytest.raises(CmemError, match="a real database is in reach"):
        sides(code, code)
    found = sides(code, code, hide=("PRODUCTION_DATABASE_URL", "STAGING_DATABASE_URL", "X; exit 9"))
    assert found.blocking == []
