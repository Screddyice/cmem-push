"""Around the move itself: a copy of the production database first, a tag on the promoted commit after."""
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from cmem_push import ledger
from fakes.stage_fakes import hub, preflight  # noqa: F401

from test_promote_gates import SCHEDULED, promote, staged


def tags(hub):
    listed = hub.repo.git("for-each-ref", "--format=%(refname:short) %(objectname)", "refs/tags", cwd=hub.repo.origin)
    return dict(line.split() for line in listed.splitlines())


def database(tmp_path):
    path = tmp_path / "prod.db"
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript("CREATE TABLE notes (text); INSERT INTO notes VALUES ('kept');")
    return path


def test_the_promoted_commit_is_tagged_with_the_time_in_utc(run_cli, hub, preflight):
    sha = staged(hub)
    code, found, err = promote(run_cli, hub)
    assert code == 0, err
    assert re.fullmatch(r"prod-\d{8}-\d{6}", found["tag"]) and tags(hub) == {found["tag"]: sha}
    assert f"tagged {sha[:8]} as {found['tag']}" in err
    assert ledger.last("promote")["detail"]["tag"] == found["tag"]


def test_an_empty_format_means_no_tag(run_cli, hub, preflight):
    (hub.repo.path / ".cmem-push.json").write_text(json.dumps({"promote": {"tag": ""}}))
    staged(hub)
    code, found, err = promote(run_cli, hub)
    assert code == 0 and found["promoted"] and found["tag"] == "" and tags(hub) == {} and "tagged" not in err


def test_a_tag_that_cannot_be_pushed_fails_the_run_and_says_production_did_move(run_cli, hub, preflight):
    (hub.repo.path / ".cmem-push.json").write_text(json.dumps({"promote": {"tag": "live"}}))
    hub.repo.git("push", "-q", "origin", "main:refs/tags/live")
    before, sha = hub.tip("main"), staged(hub)
    code, found, err = promote(run_cli, hub)
    assert code == 1 and hub.tip("main") == sha and found["promoted"]["to"] == sha
    assert tags(hub) == {"live": before}, "an older tag is never moved"
    assert len(found["failed"]) == 1 and found["failed"][0].startswith("the tag live could not be pushed")
    assert f"promoted main from {before[:8]} to {sha[:8]}" in err and "production moved, but the tag live" in err


def test_the_production_database_is_copied_before_production_moves(run_cli, hub, preflight, tmp_path):
    before = hub.tip("main")
    staged(hub)
    code, found, err = promote(run_cli, hub, env={**SCHEDULED, "PRODUCTION_DATABASE_URL": str(database(tmp_path))})
    assert code == 0, err
    made = Path(found["backup"])
    assert made.name.endswith(f"-{before[:8]}.db") and f"backed up the production database to {made}" in err
    with closing(sqlite3.connect(made)) as conn:
        assert conn.execute("SELECT text FROM notes").fetchall() == [("kept",)]
    names = [step["name"] for step in ledger.last("promote")["detail"]["steps"]]
    assert names == ["read", "preflight", "back up", "move production", "tag"]


def test_a_database_that_cannot_be_backed_up_stops_the_run_before_anything_moves(run_cli, hub, preflight, tmp_path):
    before = hub.tip("main")
    staged(hub)
    junk = tmp_path / "junk.db"
    junk.write_text("not a database\n" * 100)
    for path, said in ((tmp_path / "gone.db", "is not on this machine"), (junk, "could not be backed up")):
        code, found, err = promote(run_cli, hub, env={**SCHEDULED, "PRODUCTION_DATABASE_URL": str(path)})
        assert code == 3 and hub.tip("main") == before and tags(hub) == {} and said in err, path


def test_a_dry_run_names_what_would_follow_and_makes_no_copy(run_cli, hub, preflight, tmp_path, sandbox):
    staged(hub)
    code, found, err = promote(run_cli, hub, "--dry-run", env={"PRODUCTION_DATABASE_URL": str(database(tmp_path))})
    assert code == 0 and found["would_run"] == ["database backup", "tag"] and found["backup"] == ""
    assert "would also run: database backup, tag" in err
    assert tags(hub) == {} and not (sandbox / ".cmem-push" / "dev" / "backups").exists()
