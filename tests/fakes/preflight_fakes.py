"""Fixtures for the preflight tests. Import the ones a test file needs:

    from fakes.preflight_fakes import fake_psql  # noqa: F401

fake_psql
    Points CMEM_PUSH_PSQL at tests/fakes/psql. fake_psql.answer(match, stdout="", stderr="", code=0,
    sleep=0) adds an answer for calls whose argv (joined by spaces) matches the regex; a call nothing
    matches exits 2 like a refused connection. fake_psql.calls() returns each call as
    {"argv", "password", "options"}.
"""
import json
import sys
from pathlib import Path

import pytest

FAKES = Path(__file__).resolve().parent


class FakePsql:
    def __init__(self, state: Path):
        self.state, self.log = state, Path(str(state) + ".log")
        self.state.write_text(json.dumps({"answers": []}))

    def answer(self, match, stdout="", stderr="", code=0, sleep=0):
        data = json.loads(self.state.read_text())
        data["answers"].append({"match": match, "stdout": stdout, "stderr": stderr, "code": code, "sleep": sleep})
        self.state.write_text(json.dumps(data))

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []


@pytest.fixture
def fake_psql(sandbox, monkeypatch):
    state = sandbox / "fake-psql.json"
    monkeypatch.setenv("CMEM_PUSH_PSQL", str(FAKES / "psql"))
    monkeypatch.setenv("CMEM_PUSH_FAKE_PSQL_STATE", str(state))
    return FakePsql(state)


USERS = "CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT NOT NULL);"
POSTS = "CREATE TABLE posts (id INTEGER PRIMARY KEY, user_id INTEGER REFERENCES users (id), body TEXT);"
EMAIL = "ALTER TABLE users ADD COLUMN email TEXT;"
ROWS = "INSERT INTO users VALUES (1, 'ada'), (2, 'bob'); INSERT INTO posts VALUES (1, 1, 'hello'), (2, 2, 'hi');"


class Shop:
    """A throwaway repo with a sqlite database: production (main) has two migrations and a seed, and
    staging holds everything main does. shop.on(branch, {path: text or None}) commits files there (None
    removes one); shop.config(**database) rewrites .cmem-push.json's "database" on main and merges main
    into staging. The work tree is left on the branch last written to."""

    def __init__(self, repo, files=None, **database):
        self.repo, self.path = repo, repo.path
        self.on("main", files or {"migrations/0001_users.sql": USERS, "migrations/0002_posts.sql": POSTS,
                                  "seed.sql": ROWS, ".env.example": "API_URL=\nexport TOKEN=\n# a comment\n"})
        self.config(**(database or {"seed": "seed.sql"}))

    def on(self, branch, files, message="change"):
        self.repo.git("checkout", "-q", branch)
        for name, text in files.items():
            target = self.path / name
            if text is None:
                self.repo.git("rm", "-q", "--", name)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text)
                self.repo.git("add", "--", name)
        self.repo.git("commit", "-q", "-m", message)
        return self.repo.git("rev-parse", "HEAD")

    def config(self, **database):
        self.on("main", {".cmem-push.json": json.dumps({"base": "staging", "production": "main",
                                                        "database": database})}, "config")
        self.repo.git("checkout", "-q", "staging")
        self.repo.git("merge", "-q", "--no-edit", "main")

    def push(self, *refspecs):
        """Send main and staging (or the given refspecs) to the origin the fake GitHub repo stands for."""
        self.repo.git("push", "-q", "--force", "origin", *(refspecs or ("main", "staging")))

    def load(self):
        from cmem_push import config
        return config.load(self.path)


@pytest.fixture
def shop(git_repo):
    return Shop(git_repo)


def app_code(*steps, refuse_newer=True, then=""):
    """The text of a tiny app whose migrations are code: run with python, it opens or creates the database
    at $CMEM_PUSH_DB and runs each SQL step the file has not had yet, counting them in user_version. A
    database newer than the code is refused (exit 1) unless refuse_newer is False. `then` is extra Python
    that runs last, with the open connection as db."""
    return f'''import os, sqlite3, sys
STEPS = {list(steps)!r}
db = sqlite3.connect(os.environ["CMEM_PUSH_DB"], isolation_level=None)
at = db.execute("PRAGMA user_version").fetchone()[0]
if at > len(STEPS) and {refuse_newer!r}:
    sys.exit("this database is newer than this build")
for number, sql in enumerate(STEPS, 1):
    if number > at:
        db.executescript(sql + f"; PRAGMA user_version = {{number}};")
{then}
'''


OPEN = f'"{sys.executable}" app.py'  # database.rehearse.open for a checkout that holds app_code() as app.py
SEED = f'"{sys.executable}" -c "import os, sqlite3; db = sqlite3.connect(os.environ[\'CMEM_PUSH_DB\']); ' \
       f'db.executescript(open(\'seed.sql\').read()); db.commit()"'


@pytest.fixture
def appshop(git_repo):
    """A shop whose migrations are code: main holds app.py (two steps, schema version 2) and seed.sql,
    and the app engine is configured to open and seed with them."""
    return Shop(git_repo, {"app.py": app_code(USERS, POSTS) + "SCHEMA_VERSION = 2\n", "seed.sql": ROWS},
                engine="app", rehearse={"open": OPEN, "seed": SEED},
                version={"file": "app.py", "pattern": r"SCHEMA_VERSION = (\d+)"})
