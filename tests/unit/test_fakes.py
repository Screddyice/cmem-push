"""The helpers other tests lean on keep their own promises."""
import json
import os
import plistlib
import subprocess
import sys
from pathlib import Path

import pytest

from cmem_push import gh, proc, schedule
from fakes.hourly_fakes import tool  # noqa: F401
from fakes.install_fakes import land, only_sandbox_agents, tool_repo  # noqa: F401
from fakes.model_fakes import fake_router  # noqa: F401
from fakes.pr_fakes import pr_world  # noqa: F401
from fakes.review_fakes import scene  # noqa: F401
from fakes.stage_fakes import hub, preflight  # noqa: F401
from fakes.timer_fakes import timers  # noqa: F401

SLUG, NOWHERE = "acme/widget", "deadbeef" * 5
UNKNOWN = f"No commit found for SHA: {NOWHERE} .HTTP 422."  # GitHub's own words for a commit it does not have
FAKES = Path(__file__).resolve().parents[1] / "fakes"
STRICT = FAKES / "strict_mcp"
LESSONS = FAKES / "lessons_mcp"
ROUTER = FAKES / "router"
PROVING = FAKES / "proving_router"


@pytest.mark.parametrize("start", ["main", "feature", "detached"])
def test_land_goes_back_to_where_it_was_called_from(tool_repo, start):  # noqa: F811
    if start == "feature":
        tool_repo.git("checkout", "-q", "-b", "feature")
        tool_repo.commit("feature.txt", "mine\n", "my own change")
    elif start == "detached":
        tool_repo.git("checkout", "-q", "--detach")
    was = tool_repo.git("rev-parse", "HEAD")

    sha = land(tool_repo, "staging")

    assert tool_repo.git("rev-parse", "--abbrev-ref", "HEAD").strip() == ("HEAD" if start == "detached" else start)
    assert tool_repo.git("rev-parse", "HEAD") == was != sha


def line(**message) -> bytes:
    return json.dumps({"jsonrpc": "2.0", **message}).encode() + b"\n"


@pytest.fixture
def strict():
    """The strict server past its handshake, with a call (id 2) sent and not answered yet."""
    with subprocess.Popen([sys.executable, str(STRICT)], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as server:
        server.stdin.write(line(id=1, method="initialize", params={}))
        server.stdin.flush()
        assert json.loads(server.stdout.readline())["id"] == 1
        server.stdin.write(line(method="notifications/initialized")
                           + line(id=2, method="tools/call", params={"name": "jev_decide", "arguments": {}}))
        server.stdin.flush()
        yield server
        server.kill()


def test_the_strict_server_answers_a_second_call_sent_before_the_first_is_answered(strict):
    # Longer than one read of the server (65,536 bytes), so part of it is still to come when the first is
    # handled. Any one byte lost from "[],[],..." makes the line invalid.
    strict.stdin.write(line(id=3, method="tools/call",
                            params={"name": "jev_decide", "arguments": {"pad": [[]] * 60_000}}))
    strict.stdin.flush()
    assert [json.loads(strict.stdout.readline() or "{}").get("id") for _ in range(2)] == [2, 3]


def test_the_strict_server_drops_the_calls_of_a_client_that_hung_up(strict):
    strict.stdin.write(line(id=3, method="tools/call", params={"name": "jev_decide", "arguments": {}}))
    strict.stdin.close()
    assert strict.stdout.read() == b""


def test_pr_world_knows_the_commits_of_its_repo_and_no_others(pr_world):  # noqa: F811
    head = pr_world.pr(7, [("a.txt", "a\n")])["headRefOid"]
    pr_world.publish()
    assert [run["name"] for run in gh.check_runs(SLUG, head)] == ["test"]
    with pytest.raises(gh.GhError, match=UNKNOWN):
        gh.check_runs(SLUG, NOWHERE)
    later = pr_world.repo.commit("b.txt", "b\n", "pushed after the answers were written")
    with pytest.raises(gh.GhError, match=f"No commit found for SHA: {later}"):
        gh.check_runs(SLUG, later)
    pr_world.repo.git("push", "-q", "origin", "main")
    assert gh.check_runs(SLUG, later) == [], "a commit GitHub has, with no checks yet"


def test_a_refused_call_does_not_use_up_a_rule_that_answers_once(git_repo, fake_gh):
    fake_gh.rule(r"/check-runs", {"total_count": 0, "check_runs": []}, times=1, commits=git_repo.path)
    with pytest.raises(gh.GhError, match=UNKNOWN):
        gh.check_runs(SLUG, NOWHERE)
    assert gh.check_runs(SLUG, git_repo.git("rev-parse", "HEAD")) == []


def test_the_hub_refuses_a_commit_a_repo_and_an_issue_it_does_not_have(hub):  # noqa: F811
    sha = hub.open(1, closes=[11])
    for ask in (lambda: gh.check_runs(SLUG, NOWHERE), lambda: gh.api(f"repos/{SLUG}/commits/{NOWHERE}/pulls"),
                lambda: gh.api(f"repos/{SLUG}/commits/{NOWHERE}"), lambda: gh.set_status(SLUG, NOWHERE, "x", "success")):
        with pytest.raises(gh.GhError, match=UNKNOWN):
            ask()
    assert gh.statuses(SLUG, NOWHERE) == [], "GitHub answers this one with an empty list, also for an unknown commit"
    for ask in (lambda: gh.check_runs("acme/other", sha), lambda: gh.pr_view("acme/other", 1),
                lambda: gh.pr_list("acme/other"), lambda: gh.api(f"repos/{SLUG}/issues/99")):
        with pytest.raises(gh.GhError, match="Not Found|Could not resolve"):
            ask()
    assert gh.api(f"repos/{SLUG}/issues/11")["state"] == "open"


def test_the_hub_lists_only_the_pull_requests_that_were_asked_for(hub):  # noqa: F811
    hub.open(1)
    two = hub.open(2, base="main")
    gh.pr_merge(SLUG, 2, two, "merge")
    hub.open(3, base="main")

    def listed(**asked):
        return [pr["number"] for pr in gh.pr_list(SLUG, **asked)]
    assert (listed(), listed(base="main"), listed(head="feat/1"), listed(head="feat/9")) == ([1, 3], [3], [1], [])
    assert (listed(state="merged"), listed(state="all"), listed(state="closed")) == ([2], [1, 2, 3], [2])


def test_the_scene_answers_for_its_own_pull_request_and_commits_only(scene):  # noqa: F811
    sha = scene.head()
    gh.set_status(SLUG, sha, "cmem-push/review", "success")
    gh.pr_comment(SLUG, 7, "hello")
    assert gh.pr_view(SLUG, 7)["headRefOid"] == sha
    with pytest.raises(gh.GhError, match=UNKNOWN):
        gh.set_status(SLUG, NOWHERE, "cmem-push/review", "success")
    assert gh.pr_view(SLUG, scene.branch)["number"] == 7
    for ask in (lambda: gh.pr_view(SLUG, 8), lambda: gh.pr_view("acme/other", 7), lambda: gh.pr_comment(SLUG, 8, "hello")):
        with pytest.raises(gh.GhError, match="no rule matches"):
            ask()


def test_launchctl_refuses_another_tools_command_and_another_domain(timers, tmp_path):  # noqa: F811
    plist, here = tmp_path / "x.plist", schedule._domain()
    plist.write_bytes(plistlib.dumps({"Label": "x"}))
    for wrong in (("bootsrap", here, plist), ("daemon-reload",), ("is-active", "x"), ("bootstrap", "system", plist),
                  ("bootstrap", "gui/99999", plist)):
        assert not schedule._tool(*wrong).ok, wrong
    assert timers.loaded() == [] and schedule._tool("bootstrap", here, plist).ok and timers.loaded() == ["x"]
    # What the real one says: not in this domain, no such domain, no domain named.
    assert [schedule._tool("print", f"{where}x").code for where in (f"{here}/", "system/", "gui/99999/", "")] == [
        0, 113, 112, 64]
    assert not schedule._tool("bootout", "system/x").ok and timers.loaded() == ["x"]


def test_systemctl_refuses_what_is_not_a_unit_of_this_user(timers, sandbox):  # noqa: F811
    timers.on("linux")
    unit = sandbox / ".config" / "systemd" / "user" / "x.timer"
    unit.parent.mkdir(parents=True)
    unit.write_text("[Timer]\n")
    for wrong in (("enabel", "--now", "x.timer"), ("print", "x.timer"), ("stop", "y.service"), ("enable", "--now", "y.timer")):
        assert not schedule._tool(*wrong).ok, wrong
    assert schedule._tool("enable", "x.timer").ok and timers.loaded() == [], "without --now it starts at the next login"
    assert schedule._tool("enable", "--now", "x.timer").ok and schedule._tool("is-active", "x.timer").ok
    assert schedule._tool("disable", "x.timer").ok and timers.loaded() == ["x.timer"], "without --now it goes on"
    system = [os.environ["CMEM_PUSH_SYSTEMCTL"]]  # without --user: the machine's own units, not this user's
    assert proc.run([*system, "is-active", "x.timer"]).code in schedule.NOT_ACTIVE
    assert not proc.run([*system, "daemon-reload"]).ok and not proc.run([*system, "disable", "--now", "x.timer"]).ok
    assert schedule._tool("disable", "--now", "x.timer").ok and timers.loaded() == []


def asked(fake, *argv, stdin="", env=None, cwd=None):
    """Run a fake binary the way a test's command would, and return the finished process."""
    return subprocess.run([str(fake), *map(str, argv)], input=stdin, capture_output=True, text=True,
                          env={**os.environ, **(env or {})}, cwd=cwd)


def test_fake_gh_pr_view_and_list_return_only_the_json_fields_asked_for(fake_gh):
    fake_gh.rule(r"^pr view 7 ", {"number": 7, "title": "Fix retries", "body": "secret extra", "state": "OPEN"})
    fake_gh.rule(r"^pr list ", [{"number": 7, "title": "Fix retries", "body": "secret extra"}])
    view = json.loads(asked(FAKES / "gh", "pr", "view", "7", "--repo", SLUG, "--json", "number,title").stdout)
    listed = json.loads(asked(FAKES / "gh", "pr", "list", "--repo", SLUG, "--json", "number").stdout)
    assert view == {"number": 7, "title": "Fix retries"}
    assert listed == [{"number": 7}]


def test_pr_world_answers_only_the_head_and_the_repo_that_were_asked_for(pr_world):  # noqa: F811
    pr_world.pr(7, [("a.txt", "a\n")])
    pr_world.pr(8, [("b.txt", "b\n")])
    pr_world.publish()
    assert [pr["number"] for pr in gh.pr_list(SLUG, base="main", head="pr-7", fields="number,headRefName")] == [7]
    assert gh.pr_list(SLUG, base="main", head="pr-9", fields="number") == []
    assert gh.pr_view(SLUG, 7, "number,title") == {"number": 7, "title": "Change 7"}
    with pytest.raises(gh.GhError, match="no rule matches"):
        gh.api("graphql", "POST", {"query": "query", "owner": "other", "name": "widget", "number": 7})
    with pytest.raises(gh.GhError, match="no rule matches"):
        gh.api("graphql", "POST", {"query": "query", "owner": "acme", "name": "other", "number": 7})


def test_the_scene_returns_only_the_json_fields_asked_for_and_its_own_repo(scene):  # noqa: F811
    scene.head()
    assert gh.pr_view(SLUG, 7, "number,title") == {"number": 7, "title": "Fix retries"}
    with pytest.raises(gh.GhError, match="no rule matches"):
        gh.api("graphql", "POST", {"query": "reviewThreads", "owner": "other", "name": "widget", "number": 7})


def test_the_hub_refuses_a_missing_workflow_a_missing_base_and_a_write_to_check_runs(hub):  # noqa: F811
    sha = hub.open(1)
    with pytest.raises(gh.GhError, match="Not Found|workflow"):
        gh.run(["api", f"repos/{SLUG}/actions/workflows/missing.yml/dispatches", "--method", "POST", "-f", "ref=staging"])
    with pytest.raises(gh.GhError, match="not exist|Not Found|unknown"):
        gh.run(["pr", "edit", "1", "--repo", SLUG, "--base", "no-such-branch"])
    with pytest.raises(gh.GhError, match="POST|method|Not Found"):
        gh.api(f"repos/{SLUG}/commits/{sha}/check-runs?per_page=100", "POST")
    assert gh.pr_view(SLUG, 1, "baseRefName") == {"baseRefName": "staging"}


def test_the_fake_router_refuses_a_command_or_flag_it_does_not_have(fake_router, tmp_path):  # noqa: F811
    for argv in (["status"], ["run", "--host", "claude"],
                 ["run", "--host", "claude", "--cwd", str(tmp_path), "--fast"]):
        done = asked(ROUTER, *argv, stdin="task")
        assert done.returncode != 0, argv
    ok = asked(ROUTER, "run", "--host", "claude", "--cwd", str(tmp_path), stdin="task")
    assert ok.returncode == 0 and json.loads(ok.stdout.splitlines()[-1])["ok"] is True


def test_the_proving_router_writes_nothing_when_asked_to_be_read_only(tmp_path, monkeypatch):
    state = tmp_path / "router.json"
    state.write_text(json.dumps({"files": {"proof.txt": "written\n"}, "entry": {"ok": True, "attempts": []}}))
    monkeypatch.setenv("CMEM_PUSH_FAKE_ROUTER_STATE", str(state))
    work = tmp_path / "work"
    work.mkdir()
    done = asked(PROVING, "run", "--host", "claude", "--cwd", work, "--read-only", stdin="task", cwd=work)
    assert done.returncode == 0 and not (work / "proof.txt").exists()
    done = asked(PROVING, "run", "--host", "claude", "--cwd", work, stdin="task", cwd=work)
    assert done.returncode == 0 and (work / "proof.txt").read_text() == "written\n"


def test_lessons_mcp_refuses_a_call_before_the_handshake_and_an_unknown_source(tmp_path, monkeypatch):
    state = tmp_path / "lessons.json"
    state.write_text(json.dumps({"corpus": {"rows": [{"id": 1, "text": "kept"}]}, "mem": {"rows": []}}))
    monkeypatch.setenv("CMEM_PUSH_FAKE_LESSONS_STATE", str(state))
    early = subprocess.run([sys.executable, str(LESSONS), "corpus"], capture_output=True, text=True,
                           input=json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                             "params": {"name": "corpus_search",
                                                        "arguments": {"task": "t", "limit": 1}}}) + "\n")
    answer = json.loads(early.stdout.splitlines()[0])
    assert "error" in answer and early.returncode == 0
    unknown = subprocess.run([sys.executable, str(LESSONS), "other"], capture_output=True, text=True)
    assert unknown.returncode != 0


def test_the_strict_server_refuses_a_tool_it_does_not_have(strict):
    strict.stdin.write(line(id=3, method="tools/call", params={"name": "not_a_tool", "arguments": {}}))
    strict.stdin.flush()
    first, second = json.loads(strict.stdout.readline()), json.loads(strict.stdout.readline())
    assert first["id"] == 2 and "result" in first
    assert second["id"] == 3 and "error" in second


def test_the_preflight_stub_refuses_a_ref_that_does_not_exist(git_repo, preflight):  # noqa: F811
    preflight.answer(ok=True)
    src = Path(__file__).resolve().parents[2] / "src"
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(src), str(preflight.plan.parent)])}
    missing = subprocess.run(
        [sys.executable, "-c",
         "from types import SimpleNamespace\nfrom cmem_push.preflight import run_preflight\n"
         f"run_preflight(SimpleNamespace(repo={str(git_repo.path)!r}), 'no-such-ref', 'main')\n"],
        capture_output=True, text=True, env=env)
    assert missing.returncode != 0
    sha = git_repo.git("rev-parse", "HEAD")
    found = subprocess.run(
        [sys.executable, "-c",
         "from types import SimpleNamespace\nfrom cmem_push.preflight import run_preflight\n"
         f"print(run_preflight(SimpleNamespace(repo={str(git_repo.path)!r}), {sha!r}, {sha!r}).ok)\n"],
        capture_output=True, text=True, env=env)
    assert found.returncode == 0 and found.stdout.strip() == "True"


def test_the_hourly_fake_review_refuses_the_push_flag_the_real_command_does_not_have(tool):
    done = subprocess.run([sys.executable, "-P", "-m", "cmem_push", "review", "--push", "--repo",
                           str(tool.repo.path), "--json"],
                          env={**os.environ, "PYTHONPATH": str(tool.folder / "src")},
                          capture_output=True, text=True)
    assert done.returncode != 0
    assert tool.calls() == []
    done = subprocess.run([sys.executable, "-P", "-m", "cmem_push", "review", "--all", "--repo",
                           str(tool.repo.path), "--json"],
                          env={**os.environ, "PYTHONPATH": str(tool.folder / "src")},
                          capture_output=True, text=True)
    assert done.returncode == 0 and tool.ran() == [["review", "--all", "--repo", str(tool.repo.path), "--json"]]
