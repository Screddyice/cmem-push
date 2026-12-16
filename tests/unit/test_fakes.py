"""The helpers other tests lean on keep their own promises."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

from fakes.install_fakes import land, only_sandbox_agents, tool_repo  # noqa: F401

STRICT = Path(__file__).resolve().parents[1] / "fakes" / "strict_mcp"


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
        server.stdin.write(line(method="notifications/initialized") + line(id=2, method="tools/call", params={}))
        server.stdin.flush()
        yield server
        server.kill()


def test_the_strict_server_answers_a_second_call_sent_before_the_first_is_answered(strict):
    # Longer than one read of the server (65,536 bytes), so part of it is still to come when the first is
    # handled. Any one byte lost from "[],[],..." makes the line invalid.
    strict.stdin.write(line(id=3, method="tools/call", params=[[]] * 60_000))
    strict.stdin.flush()
    assert [json.loads(strict.stdout.readline() or "{}").get("id") for _ in range(2)] == [2, 3]


def test_the_strict_server_drops_the_calls_of_a_client_that_hung_up(strict):
    strict.stdin.write(line(id=3, method="tools/call", params={}))
    strict.stdin.close()
    assert strict.stdout.read() == b""
