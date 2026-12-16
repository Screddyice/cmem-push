"""End to end: status, run as the real CLI in a subprocess against throwaway git repos."""
import json

from cmem_push import ledger


def test_status_outside_a_git_repo_is_exit_2_with_valid_json(run_cli, tmp_path):
    code, out, err = run_cli("status", "--repo", tmp_path, "--json")
    assert code == 2
    assert json.loads(out)["ok"] is False and "not a git repository" in json.loads(out)["error"]
    assert "not a git repository" in err


def test_invalid_config_json_is_exit_2_naming_the_file(run_cli, git_repo):
    (git_repo.path / ".cmem-push.json").write_text("{not json")
    code, out, err = run_cli("status", "--json", cwd=git_repo.path)
    assert code == 2 and ".cmem-push.json" in err
    assert ".cmem-push.json" in json.loads(out)["error"]


def test_status_without_an_origin_remote_uses_the_path(run_cli, git_repo):
    git_repo.git("remote", "remove", "origin")
    code, out, err = run_cli("status", "--json", cwd=git_repo.path)
    assert code == 0, err
    assert json.loads(out)["repo"] == str(git_repo.path)
    assert ledger.last("status")["repo"] == str(git_repo.path)


def test_status_on_a_detached_head_records_no_branch(run_cli, git_repo):
    git_repo.git("checkout", "-q", "--detach")
    code, _, err = run_cli("status", cwd=git_repo.path)
    assert code == 0, err
    row = ledger.last("status")
    assert row["branch"] == "" and row["sha"] == git_repo.git("rev-parse", "HEAD")


def test_status_reports_runs_pr_timings_and_last_stage_and_promote(run_cli, git_repo):
    for sha, ms, outcome in (("a1", 1000, "ok"), ("a2", 3000, "failed"), ("a3", 8000, "ok")):
        ledger.record_run("pr", "acme/widget", "feat", sha, "2026-01-01T00:00:00+00:00", ms, outcome)
    ledger.record_run("stage", "acme/widget", "staging", "s1", "2026-01-02T00:00:00+00:00", 40, "ok")
    ledger.record_run("promote", "acme/widget", "staging", "p1", "2026-01-03T00:00:00+00:00", 90, "blocked")
    ledger.record_run("pr", "acme/elsewhere", "feat", "zz", "2026-01-04T00:00:00+00:00", 99999, "ok")
    ledger.record_run("stage", "acme/elsewhere", "staging", "zs", "2026-01-05T00:00:00+00:00", 1, "ok")
    ledger.record_run("promote", "acme/elsewhere", "staging", "zp", "2026-01-05T00:00:00+00:00", 1, "ok")
    code, out, _ = run_cli("status", "--json", cwd=git_repo.path)
    data = json.loads(out)
    assert code == 0 and data["repo"] == "acme/widget" and data["channel"] == "dev"
    assert [run["sha"] for run in data["runs"]] == ["p1", "s1", "a3", "a2", "a1"]
    # a2 failed, so it opened no PR and does not count towards how long opening one takes
    assert data["pr"] == {"count": 2, "last_ms": 8000, "median_ms": 4500}
    assert data["last_stage"]["sha"] == "s1" and data["last_promote"]["outcome"] == "blocked"
    code, text, _ = run_cli("status", cwd=git_repo.path)
    assert code == 0 and "PRs opened: 2, last 8.0s, median 4.5s" in text and "promote" in text
    assert "status" in text


def test_status_with_an_empty_ledger(run_cli, git_repo):
    code, out, _ = run_cli("status", "--json", cwd=git_repo.path)
    data = json.loads(out)
    assert code == 0 and data["runs"] == [] and data["pr"] == {"count": 0, "last_ms": None, "median_ms": None}
    assert data["last_stage"] is None and data["last_promote"] is None


def test_the_ledger_is_migrated_once_and_reused_across_runs(run_cli, git_repo):
    for _ in range(2):
        assert run_cli("status", cwd=git_repo.path)[0] == 0
    assert ledger.migrate() == []
    assert [run["command"] for run in ledger.recent_runs()] == ["status", "status"]


def test_status_is_blocked_when_the_ledger_cannot_be_read(run_cli, git_repo, sandbox):
    blocker = sandbox / "a-file"
    blocker.write_text("")
    code, out, err = run_cli("status", "--json", cwd=git_repo.path, env={"CMEM_PUSH_HOME": str(blocker)})
    assert code == 3 and json.loads(out)["ok"] is False
    assert "cannot open the ledger" in json.loads(out)["error"] and "Traceback" not in err
