"""End to end: the real preflight command in a subprocess, against a throwaway repo, real sqlite files
and the fake gh. Nothing here reaches the network."""
import json

import pytest

from cmem_push import ledger
from fakes.preflight_fakes import EMAIL, POSTS, USERS, app_code, appshop, fake_psql, shop  # noqa: F401

STATUS = r"^api repos/acme/widget/statuses/"
PERMISSION = r"^api repos/acme/widget/collaborators/octo/permission$"


@pytest.fixture
def octo(fake_gh, monkeypatch):
    """octo runs the command and may write to the repo."""
    monkeypatch.setenv("CMEM_PUSH_ACTOR", "octo")
    fake_gh.rule(PERMISSION, {"permission": "write"})
    fake_gh.rule(STATUS, {"id": 1})
    return fake_gh


def preflight(run_cli, shop, *args):
    code, out, err = run_cli("preflight", "--repo", shop.path, "--json", *args)
    return code, json.loads(out), err


def sent(fake_gh):
    return [" ".join(call["argv"]) for call in fake_gh.calls(STATUS)]


def test_a_clean_staging_passes_and_gets_a_success_status_on_its_head(run_cli, shop, octo):
    head = shop.on("staging", {"migrations/0003_email.sql": EMAIL})
    shop.push()
    shop.repo.git("update-ref", "refs/remotes/origin/staging", "main")  # this checkout has not heard of the push
    shop.on("staging", {"migrations/0004_local.sql": "this is not SQL and was never pushed"})
    code, answer, err = preflight(run_cli, shop)
    assert code == 0, err
    assert answer["ok"] is True and answer["blocking"] == [] and answer["from"] == head
    assert answer["status"] == "success" and answer["sections"]["Is the schema right?"].startswith("Yes.")
    status, = sent(octo)
    assert f"statuses/{head} --method POST" in status and "state=success" in status
    assert "description=can go to production" in status and answer["summary"] == "can go to production"
    assert "context=cmem-push/preflight" in status
    assert "**Result: PASSED**" in err and "## Will the data migrate?" in err, "the report is the text output"
    row = ledger.last("preflight", repo="acme/widget")
    assert row["outcome"] == "ok" and [step["name"] for step in row["detail"]["steps"]] == [
        "fetch", "migration set", "database", "settings", "status"]


def test_a_failed_preflight_exits_1_and_sets_a_failure_status(run_cli, shop, octo, tmp_path):
    head = shop.on("staging", {"migrations/0002_posts.sql": POSTS.replace("body TEXT", "body TEXT, title TEXT")})
    shop.push()
    out = tmp_path / "report.md"
    code, answer, _ = preflight(run_cli, shop, "--out", out)
    assert code == 1 and answer["ok"] is False and answer["exit_code"] == 1 and len(answer["blocking"]) == 2
    status, = sent(octo)
    assert f"statuses/{head}" in status and "state=failure" in status and "2 things block" in status
    assert out.read_text().startswith("**Result: FAILED**") and "0002_posts.sql was changed" in out.read_text()
    assert ledger.last("preflight", repo="acme/widget")["outcome"] == "failed"


def test_a_check_that_cannot_run_exits_3_and_sets_no_status(run_cli, shop, octo, sandbox):
    shop.config(engine="postgres")
    shop.on("staging", {"migrations/0003_email.sql": EMAIL})
    shop.push()
    code, answer, err = preflight(run_cli, shop)
    assert code == 0 and sent(octo)[0].count("state=success") == 1, "no URL set: skipped out loud, not blocked"
    assert sum("is not set" in line for line in answer["warnings"]) == 2
    code, answer, err = run_cli("preflight", "--repo", shop.path, "--json", env={
        "PRODUCTION_DATABASE_URL": "postgres://db.internal/app", "CMEM_PUSH_PSQL": str(sandbox / "no-psql")})
    assert code == 3 and "psql was not found" in json.loads(answer)["error"]
    assert len(sent(octo)) == 1, "a blocked run posts nothing: not success, and not failure either"
    assert ledger.last("preflight", repo="acme/widget")["outcome"] == "blocked"


def test_a_status_that_cannot_be_set_blocks_the_run_and_still_gives_the_report(run_cli, shop, fake_gh, monkeypatch):
    monkeypatch.setenv("CMEM_PUSH_ACTOR", "octo")
    fake_gh.rule(PERMISSION, {"permission": "admin"})
    fake_gh.rule(STATUS, stderr="gh: Not Found (HTTP 404)", code=1)
    shop.on("staging", {"migrations/0003_email.sql": EMAIL})
    shop.push()
    code, answer, err = preflight(run_cli, shop)
    assert code == 3 and answer["ok"] is False and "HTTP 404" in answer["error"]
    assert answer["partial"]["blocking"] == [] and answer["partial"]["status"].startswith("not set: ")
    assert "**Result: PASSED**" in err and "nothing was posted" in err


def test_a_report_file_that_cannot_be_written_blocks_before_any_status(run_cli, shop, octo, tmp_path):
    shop.on("staging", {"migrations/0003_email.sql": EMAIL})
    shop.push()
    code, answer, _ = preflight(run_cli, shop, "--out", tmp_path / "no" / "such" / "folder" / "report.md")
    assert code == 3 and "could not be written" in answer["error"] and sent(octo) == []


def test_an_actor_who_cannot_write_gets_the_result_and_nothing_is_posted(run_cli, shop, fake_gh, monkeypatch):
    monkeypatch.setenv("CMEM_PUSH_ACTOR", "octo")
    fake_gh.rule(PERMISSION, {"permission": "read"})
    shop.on("staging", {"migrations/0003_email.sql": EMAIL})
    shop.push()
    code, answer, err = preflight(run_cli, shop)
    assert code == 0 and answer["ok"] is True and answer["status"] == "not set: advisory mode (octo may not write to acme/widget)"
    assert sent(fake_gh) == [] and "nothing was posted" in err


def test_a_permission_that_cannot_be_read_blocks_before_anything_runs(run_cli, shop, fake_gh, monkeypatch):
    monkeypatch.setenv("CMEM_PUSH_ACTOR", "octo")
    fake_gh.rule(PERMISSION, stderr="gh: boom (HTTP 500)", code=1)
    shop.push()
    code, answer, _ = preflight(run_cli, shop)
    assert code == 3 and "steps" not in ledger.last("preflight", repo="acme/widget")["detail"]


def test_no_publish_touches_neither_github_nor_the_status(run_cli, shop, fake_gh):
    shop.on("staging", {"migrations/0003_email.sql": EMAIL})
    shop.push()
    code, answer, _ = preflight(run_cli, shop, "--no-publish")
    assert code == 0 and answer["status"] == "not set: --no-publish" and fake_gh.calls() == []


def test_two_refs_by_hand_need_no_origin_and_set_no_status(run_cli, shop, fake_gh):
    shop.on("staging", {"migrations/0003_email.sql": EMAIL})
    shop.repo.git("tag", "v1", "main")
    shop.repo.git("remote", "remove", "origin")
    code, answer, _ = preflight(run_cli, shop, "--from", "staging", "--to", "v1")
    assert code == 0 and answer["ok"] is True and fake_gh.calls() == []
    assert answer["status"] == "not set: refs were given by hand"
    code, answer, _ = preflight(run_cli, shop, "--pr", "7", "--no-publish")
    assert code == 3 and "no GitHub origin" in answer["error"]
    for flags in (["--from", "staging"], ["--to", "v1"], ["--from", "staging", "--to", "v1", "--pr", "7"]):
        code, answer, _ = preflight(run_cli, shop, *flags)
        assert code == 2 and "--from and --to" in answer["error"]


def test_a_pull_request_is_checked_as_its_merge_and_the_status_goes_on_its_head(run_cli, shop, octo):
    shop.repo.git("checkout", "-q", "-b", "feature", "main")
    head = shop.on("feature", {"migrations/0004_email.sql": EMAIL})
    shop.on("main", {"migrations/0003_tags.sql": "CREATE TABLE tags (id INTEGER PRIMARY KEY);"})
    shop.push("main", "feature:refs/pull/7/head")
    shop.repo.git("update-ref", "refs/remotes/origin/main", "main~1")  # stale until the command fetches
    octo.rule(r"^pr view 7 ", {"number": 7, "state": "OPEN", "headRefOid": head, "baseRefName": "main"})
    code, answer, err = preflight(run_cli, shop, "--pr", "7")
    assert code == 0, err
    assert answer["from"] == head and "merged into" in answer["sections"]["What was checked"]
    assert f"statuses/{head}" in sent(octo)[0] and "state=success" in sent(octo)[0]


def test_a_pull_request_that_is_closed_or_moved_is_not_checked(run_cli, shop, octo):
    shop.repo.git("checkout", "-q", "-b", "feature", "main")
    head = shop.on("feature", {"migrations/0003_email.sql": EMAIL})
    shop.push("main", "feature:refs/pull/7/head")
    octo.rule(r"^pr view 7 ", {"number": 7, "state": "MERGED", "headRefOid": head, "baseRefName": "main"}, times=1)
    code, answer, _ = preflight(run_cli, shop, "--pr", "7")
    assert code == 2 and "is not open" in answer["error"]
    octo.rule(r"^pr view 7 ", {"number": 7, "state": "OPEN", "headRefOid": "f" * 40, "baseRefName": "main"})
    code, answer, _ = preflight(run_cli, shop, "--pr", "7")
    assert code == 3 and "moved" in answer["error"] and sent(octo) == []


def test_a_one_branch_repo_needs_a_pull_request_to_check(run_cli, shop, octo):
    shop.on("main", {".cmem-push.json": json.dumps({"base": "main", "production": "main"})})
    shop.push("main")
    code, answer, _ = preflight(run_cli, shop)
    assert code == 2 and "--pr" in answer["error"] and sent(octo) == []


def test_without_json_the_report_goes_to_stdout(run_cli, shop, octo):
    shop.on("staging", {"migrations/0003_email.sql": EMAIL})
    shop.push()
    code, out, err = run_cli("preflight", "--repo", shop.path)
    assert code == 0 and out.startswith("**Result: PASSED**") and "cmem-push/preflight: success" in out


def test_the_app_engine_runs_the_repos_own_commands_in_checkouts_of_both_sides(run_cli, appshop, octo):
    head = appshop.on("staging", {"app.py": app_code(USERS, POSTS, EMAIL) + "SCHEMA_VERSION = 3\n"})
    appshop.push()
    code, answer, err = preflight(run_cli, appshop)
    assert code == 0, err
    assert answer["sections"]["Will the data migrate?"].startswith("Yes. All 4 rows")
    assert "version went from 2 to 3" in answer["sections"]["Is the schema right?"]
    assert f"statuses/{head}" in sent(octo)[0] and "state=success" in sent(octo)[0]
    assert [step["name"] for step in ledger.last("preflight", repo="acme/widget")["detail"]["steps"]] == [
        "fetch", "database", "settings", "status"]
    head = appshop.on("staging", {"app.py": app_code(USERS, POSTS, EMAIL, "DELETE FROM posts")
                                  + "SCHEMA_VERSION = 4\n"})
    appshop.push()
    code, answer, _ = preflight(run_cli, appshop)
    assert code == 1 and any("table posts had 2 rows" in line for line in answer["blocking"])
    assert f"statuses/{head}" in sent(octo)[1] and "state=failure" in sent(octo)[1]
    assert appshop.repo.git("worktree", "list", "--porcelain").count("worktree ") == 1
