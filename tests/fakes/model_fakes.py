"""Fixtures for the fake model tools. Import the ones a test file needs:

    from fakes.model_fakes import fake_jev  # noqa: F401

fake_jev
    Points CMEM_PUSH_JEV at tests/fakes/jev. fake_jev.set(answers=None, cost=0.0, mode="ok", **more)
    says what it answers (modes are listed at the top of tests/fakes/jev). fake_jev.sent() returns
    every JSON-RPC message it read, and fake_jev.calls() the arguments of each jev_decide call.
fake_jury
    Points CMEM_PUSH_JURY_MODULE at tests/fakes/jury_module.py and CMEM_PUSH_JURY_PYTHON at this
    interpreter, and CMEM_PUSH_AVAILABILITY at a file that does not exist. fake_jury.set(chain=[...],
    models={...}, outages={...}, peers={...}, missing=[...], import_error="...") is the module's state
    (the keys are explained at the top of jury_module.py). fake_jury.calls(name=None) returns the
    logged calls. fake_jury.availability(data) writes the router's availability file.
    APPROVE and CHANGES are two ready reviews.
fake_router
    Points CMEM_PUSH_ROUTER at tests/fakes/router. fake_router.set(entry=None, code=0, **more) says
    what it prints and how it exits (the keys are explained at the top of tests/fakes/router).
    fake_router.calls() returns each call as {"argv", "stdin", "cwd"}. SERVED is the entry the real
    router prints when the first model served the task.
"""
import json
import sys
from pathlib import Path

import pytest

FAKES = Path(__file__).resolve().parent


class FakeJev:
    def __init__(self, state: Path):
        self.state, self.log = state, Path(str(state) + ".log")
        self.set()

    def set(self, answers=None, cost=0.0, mode="ok", **more):
        self.state.write_text(json.dumps({"answers": answers or {}, "cost": cost, "mode": mode, **more}))

    def sent(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def calls(self):
        return [m["params"]["arguments"] for m in self.sent() if m.get("method") == "tools/call"]


@pytest.fixture
def fake_jev(sandbox, monkeypatch):
    state = sandbox / "fake-jev.json"
    monkeypatch.setenv("CMEM_PUSH_JEV", str(FAKES / "jev"))
    monkeypatch.setenv("CMEM_PUSH_FAKE_JEV_STATE", str(state))
    return FakeJev(state)


APPROVE = {"verdict": "approve", "summary": "Nothing wrong found.", "findings": []}
CHANGES = {"verdict": "changes_requested", "summary": "One hole.",
           "findings": ["[blocking] app.py:7 the delete has no tenant filter", "[minor] app.py:2 unused import"]}


class FakeJury:
    def __init__(self, state: Path, availability: Path):
        self.state, self.log, self.availability_file = state, Path(str(state) + ".log"), availability
        self.set()

    def set(self, **state):
        self.state.write_text(json.dumps(state))

    def calls(self, name=None):
        calls = [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []
        return [call for call in calls if name is None or call["call"] == name]

    def availability(self, data):
        self.availability_file.write_text(data if isinstance(data, str) else json.dumps(data))


@pytest.fixture
def fake_jury(sandbox, monkeypatch):
    state = sandbox / "fake-jury.json"
    monkeypatch.setenv("CMEM_PUSH_JURY_MODULE", str(FAKES / "jury_module.py"))
    monkeypatch.setenv("CMEM_PUSH_JURY_PYTHON", sys.executable)
    monkeypatch.setenv("CMEM_PUSH_FAKE_JURY_STATE", str(state))
    monkeypatch.setenv("CMEM_PUSH_AVAILABILITY", str(sandbox / "availability.json"))
    return FakeJury(state, sandbox / "availability.json")


SERVED = {"host": "claude", "task_class": "implementation", "via": "claude", "model": "opus", "mode": "run",
          "ok": True, "exhausted": False, "exit": 0, "served_models": ["claude-opus-5-5"], "fallbacks": 0,
          "attempts": [{"via": "claude", "model": "opus", "ok": True, "exit": 0, "kind": None,
                        "served_models": ["claude-opus-5-5"], "seconds": 41.2}],
          "reply": "Resolved the conflict in app.py by keeping both guards."}


class FakeRouter:
    def __init__(self, state: Path):
        self.state, self.log = state, Path(str(state) + ".log")
        self.set(entry=SERVED)

    def set(self, entry=None, code=0, **more):
        self.state.write_text(json.dumps({"entry": entry or {}, "code": code, **more}))

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []


@pytest.fixture
def fake_router(sandbox, monkeypatch):
    state = sandbox / "fake-router.json"
    monkeypatch.setenv("CMEM_PUSH_ROUTER", str(FAKES / "router"))
    monkeypatch.setenv("CMEM_PUSH_FAKE_ROUTER_STATE", str(state))
    return FakeRouter(state)
