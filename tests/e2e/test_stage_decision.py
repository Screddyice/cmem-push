"""stage and promote cannot decide without Node, so they change nothing; with it, one start serves every PR."""
import json
import shutil

from fakes.stage_fakes import hub, preflight  # noqa: F401
from test_promote_gates import SCHEDULED, staged


def test_without_node_stage_and_promote_are_blocked_and_change_nothing(run_cli, hub, preflight):
    sha = staged(hub)
    hub.open(1)
    before = hub.repo.git("ls-remote", "origin")
    for command in (("stage",), ("stage", "--dry-run"), ("promote",), ("promote", "--dry-run")):
        code, _, err = run_cli(*command, "--repo", hub.repo.path, env={**SCHEDULED, "CMEM_PUSH_NODE": "/nowhere/node"})
        assert code == 3 and "Node was not found" in err, (command, err)
    assert hub.calls(r"^pr merge|--method POST") == [] and preflight.asked() == []
    assert hub.repo.git("ls-remote", "origin") == before and hub.tip("staging") == sha != hub.tip("main")


def test_the_open_pull_requests_are_decided_in_one_start_of_node(run_cli, hub, tmp_path):
    for number in (1, 2, 3, 4):
        hub.open(number, files={f"{number}.txt": "x\n"})
    log, node = tmp_path / "starts", tmp_path / "node"
    node.write_text(f'#!/bin/sh\necho start >> "{log}"\nexec "{shutil.which("node")}" "$@"\n')
    node.chmod(0o755)
    code, out, err = run_cli("stage", "--repo", hub.repo.path, "--dry-run", "--json", env={"CMEM_PUSH_NODE": str(node)})
    assert code == 0 and len(json.loads(out)["ready"]) == 4, err
    assert len(log.read_text().splitlines()) == 2, "one for the tip of the base, one for every open pull request"
