"""A router that edits the worktree, for the resolve tests.

    from fakes.resolve_fakes import editing_router  # noqa: F401

    editing_router.steps({"reply": "FILES: app.py\\nCAUSE: both sides reworded it"},   # the diagnosis
                         {"write": {"app.py": "resolved\\n"}})                         # the solver
    editing_router.calls()   # each call as {"argv", "stdin", "cwd", "step"}

The step keys are explained at the top of tests/fakes/router_edits.
"""
import json
from pathlib import Path

import pytest

FAKES = Path(__file__).resolve().parent


class EditingRouter:
    def __init__(self, state: Path):
        self.state, self.log = state, Path(str(state) + ".log")
        self.steps({})

    def steps(self, *steps):
        self.state.write_text(json.dumps({"steps": list(steps)}))
        self.log.unlink(missing_ok=True)

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []


@pytest.fixture
def editing_router(sandbox, monkeypatch):
    state = sandbox / "editing-router.json"
    monkeypatch.setenv("CMEM_PUSH_ROUTER", str(FAKES / "router_edits"))
    monkeypatch.setenv("CMEM_PUSH_FAKE_ROUTER_STATE", str(state))
    return EditingRouter(state)
