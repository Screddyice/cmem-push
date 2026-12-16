import os
import shutil
import sys

import pytest

from cmem_push import CmemError, router
from fakes.model_fakes import FAKES, SERVED, fake_router  # noqa: F401

FAILED_FIRST = {"via": "codex", "model": "gpt-6.2-astra", "ok": False, "exit": 1, "kind": "auth",
                "served_models": [], "seconds": 2.1}
EXHAUSTED = {**SERVED, "ok": False, "exhausted": True, "exit": 1, "served_models": [], "reply": "401 Unauthorized",
             "attempts": [FAILED_FIRST, {"via": "cursor", "model": "grok-4.7-high", "ok": False, "exit": 1,
                                         "kind": "quota", "served_models": [], "seconds": 3.0}]}


def blocked(match):
    return pytest.raises(router.RouterError, match=match)


def test_run_calls_the_router_and_reports_the_model_that_served(fake_router, tmp_path):
    result = router.run("claude", "Resolve the conflict in app.py.", tmp_path)
    assert result == router.RouterResult(ok=True, model="claude-opus-5-5", output=SERVED["reply"],
                                         attempts=SERVED["attempts"], reason="", via="claude")
    call, = fake_router.calls()
    assert call["argv"] == ["run", "--host", "claude", "--cwd", str(tmp_path)]
    assert call["stdin"] == "Resolve the conflict in app.py."  # the brief goes in on stdin, whatever it starts with
    assert os.path.realpath(call["cwd"]) == os.path.realpath(tmp_path)  # and the router itself starts in that folder


def test_read_only_and_escalate_are_passed_only_when_asked(fake_router, tmp_path):
    router.run("codex", "Diagnose.", tmp_path, read_only=True, escalate=True)
    assert fake_router.calls()[0]["argv"] == ["run", "--host", "codex", "--cwd", str(tmp_path), "--read-only",
                                              "--escalate"]


def test_the_routed_model_is_reported_when_the_provider_named_none(fake_router, tmp_path):
    fake_router.set(entry={**SERVED, "served_models": []})
    assert router.run("claude", "task", tmp_path).model == "opus"
    fake_router.set(entry={**SERVED, "served_models": ["claude-opus-5-5", "claude-haiku-5"]})
    assert router.run("claude", "task", tmp_path).model == "claude-opus-5-5, claude-haiku-5"


def test_a_fallback_shows_every_attempt_and_the_model_that_finally_served(fake_router, tmp_path):
    served = {**SERVED, "via": "cursor", "model": "grok-4.7-high", "served_models": ["Grok 4.7"], "fallbacks": 1,
              "attempts": [FAILED_FIRST, {"via": "cursor", "model": "grok-4.7-high", "ok": True, "seconds": 9.0}]}
    fake_router.set(entry=served, stderr="route-model: codex:gpt-6.2-astra failed (auth); retrying on cursor\n")
    result = router.run("codex", "task", tmp_path)
    assert (result.ok, result.model, result.via) == (True, "Grok 4.7", "cursor")
    assert [a["ok"] for a in result.attempts] == [False, True]


def test_every_model_failing_is_not_ok_and_says_what_each_did(fake_router, tmp_path):
    fake_router.set(entry=EXHAUSTED, code=1)
    result = router.run("codex", "task", tmp_path)
    assert result.ok is False and result.model is None and len(result.attempts) == 2
    assert result.reason == "every model failed: codex:gpt-6.2-astra (auth); cursor:grok-4.7-high (quota)"
    assert result.output == "401 Unauthorized"


def test_no_router_is_blocked(fake_router, sandbox, tmp_path, monkeypatch):
    monkeypatch.setenv("CMEM_PUSH_ROUTER", str(sandbox / "no-router"))
    with blocked("no-router") as stop:
        router.run("claude", "task", tmp_path)
    assert stop.value.exit_code == 3 and isinstance(stop.value, CmemError)
    monkeypatch.delenv("CMEM_PUSH_ROUTER")
    monkeypatch.setenv("PATH", str(tmp_path))  # nothing on the PATH, and the temp HOME has no ~/.local/bin
    with blocked("CMEM_PUSH_ROUTER"):
        router.run("claude", "task", tmp_path)


def test_the_default_router_is_route_model_on_the_path_then_in_the_home_folder(fake_router, sandbox, tmp_path, monkeypatch):
    monkeypatch.delenv("CMEM_PUSH_ROUTER")
    monkeypatch.setenv("PATH", os.pathsep.join([str(tmp_path), os.path.dirname(sys.executable), "/usr/bin", "/bin"]))
    home_copy = sandbox / ".local" / "bin" / "route-model"
    home_copy.parent.mkdir(parents=True)
    shutil.copy(FAKES / "router", home_copy)
    assert router.binary() == str(home_copy) and router.run("claude", "task", tmp_path).ok
    shutil.copy(FAKES / "router", tmp_path / "route-model")
    assert router.binary() == str(tmp_path / "route-model")
    monkeypatch.setenv("CMEM_PUSH_ROUTER", "route-model")  # a bare name is looked up on the PATH
    assert router.binary() == str(tmp_path / "route-model")


def test_a_router_that_cannot_start_is_blocked(fake_router, tmp_path, monkeypatch):
    broken = tmp_path / "route-model"
    broken.write_text("#!/no/such/interpreter\n")
    broken.chmod(0o755)
    monkeypatch.setenv("CMEM_PUSH_ROUTER", str(broken))
    with blocked("could not start"):
        router.run("claude", "task", tmp_path)


def test_a_router_that_runs_out_of_time_is_blocked(fake_router, tmp_path):
    fake_router.set(entry=SERVED, sleep=30)
    with blocked("did not finish in 0.5s"):
        router.run("claude", "task", tmp_path, timeout=0.5)


@pytest.mark.parametrize("state, why", [
    ({"stdout": "Traceback (most recent call last)", "code": 1, "stderr": "KeyError: 'routes'\n"}, "KeyError: 'routes'"),
    ({"stdout": "", "code": 2, "stderr": "error: argument --host: invalid choice\n"}, "invalid choice"),
    ({"entry": {"ok": True}, "code": 0}, "unknown shape"),
    ({"entry": {**SERVED, "ok": False}, "code": 0}, "does not agree"),
    ({"entry": SERVED, "code": 1}, "does not agree"),
    ({"entry": {**SERVED, "attempts": "none"}, "code": 0}, "unknown shape"),
    ({"stdout": "[1, 2]", "code": 0}, "no result"),
])
def test_an_answer_the_router_did_not_give_cleanly_is_blocked(fake_router, tmp_path, state, why):
    fake_router.set(**state)
    with blocked(why):
        router.run("claude", "task", tmp_path)


def test_a_secret_in_the_task_is_never_sent(fake_router, tmp_path):
    with blocked("secret pattern; nothing was sent"):
        router.run("claude", "fix the hunk: TOKEN = 'ghp_" + "a1B2" * 9 + "'", tmp_path)
    assert fake_router.calls() == []


def test_a_bad_host_an_empty_task_or_a_missing_folder_never_reaches_the_router(fake_router, tmp_path):
    for host in ("--escalate", "", "claude code"):
        with pytest.raises(ValueError):
            router.run(host, "task", tmp_path)
    with pytest.raises(ValueError):
        router.run("claude", "   ", tmp_path)
    with blocked("no such folder"):
        router.run("claude", "task", tmp_path / "gone")
    assert fake_router.calls() == []


def test_a_relative_router_path_is_read_from_where_the_command_was_run(fake_router, tmp_path, monkeypatch):
    here = os.path.dirname(os.environ["CMEM_PUSH_ROUTER"])
    monkeypatch.chdir(here)
    monkeypatch.setenv("CMEM_PUSH_ROUTER", "./" + os.path.basename(os.environ["CMEM_PUSH_ROUTER"]))
    assert router.run("claude", "task", tmp_path).ok  # the router itself starts in tmp_path, not here


@pytest.mark.parametrize("served", [1, True, "claude-opus-5-5", {"a": 1}, False, 0, "", {}])
def test_served_models_that_are_not_a_list_are_an_unknown_shape(fake_router, tmp_path, served):
    fake_router.set(entry={**SERVED, "served_models": served})
    with blocked("unknown shape"):
        router.run("claude", "task", tmp_path)


@pytest.mark.parametrize("name", ["model", "via", "reply"])
@pytest.mark.parametrize("value", [5, False, [], {}])
def test_a_text_field_that_is_not_text_is_an_unknown_shape_not_a_field_left_out(fake_router, tmp_path, name, value):
    fake_router.set(entry={**SERVED, name: value})
    with blocked("unknown shape"):
        router.run("claude", "task", tmp_path)


@pytest.mark.parametrize("name", ["served_models", "model", "via", "reply"])
def test_a_field_that_is_null_or_left_out_is_one_the_router_did_not_give(fake_router, tmp_path, name):
    for entry in ({**SERVED, name: None}, {key: value for key, value in SERVED.items() if key != name}):
        fake_router.set(entry=entry)
        assert router.run("claude", "task", tmp_path).ok


def test_the_router_is_started_with_the_jurys_own_hook_off(fake_router, tmp_path, monkeypatch):
    """A model the router starts must not set off the LLM Jury's review hook on every answer it gives."""
    monkeypatch.setenv("LLMJURY_CROSS_REVIEW", "on")
    router.run("claude", "task", tmp_path)
    assert fake_router.calls()[0]["jury"] == "off" and os.environ["LLMJURY_CROSS_REVIEW"] == "on"
