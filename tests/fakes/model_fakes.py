"""Fixtures for the fake model tools. Import the ones a test file needs:

    from fakes.model_fakes import fake_jev  # noqa: F401

fake_jev
    Points CMEM_PUSH_JEV at tests/fakes/jev. fake_jev.set(answers=None, cost=0.0, mode="ok", **more)
    says what it answers (modes are listed at the top of tests/fakes/jev). fake_jev.sent() returns
    every JSON-RPC message it read, and fake_jev.calls() the arguments of each jev_decide call.
"""
import json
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
