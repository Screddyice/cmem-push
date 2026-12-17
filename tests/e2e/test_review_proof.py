"""End to end: `cmem-push review` proves a blocking finding before it blocks."""
import json
from pathlib import Path

import pytest

from cmem_push import records
from fakes.model_fakes import CHANGES, SERVED, fake_jev, fake_jury, fake_router  # noqa: F401
from fakes.review_fakes import scene  # noqa: F401

WRITER = Path(__file__).resolve().parents[1] / "fakes" / "proving_router"
TESTS = "for t in tests/*.sh; do sh \"$t\" || exit 1; done"
FAILING = "grep -q tenant app.txt || { echo 'FAILED: delete has no tenant filter'; exit 1; }\n"


@pytest.fixture
def proving(scene, fake_router, fake_jury, fake_jev, monkeypatch):
    """PR 7 with a test command, a reviewer that reports one blocking and one minor finding, and a router that writes."""
    monkeypatch.setenv("CMEM_PUSH_ROUTER", str(WRITER))
    (scene.repo.path / ".cmem-push.json").write_text(json.dumps({"commands": {"test": TESTS}}))
    scene.repo.commit("tests/base.sh", "exit 0\n")
    scene.head("app.txt", "delete(name)\n")
    fake_jury.set(chain=["codex"], peers={"codex": CHANGES})
    fake_jev.set(answers={"safe_to_merge": {"noul": 0.9}})
    return fake_router


def review(run_cli, scene):
    code, out, err = run_cli("review", "7", "--repo", scene.repo.path, "--json")
    return code, json.loads(out), err


def test_a_confirmed_finding_fails_the_pr_and_its_test_is_kept_and_posted(run_cli, scene, proving):
    proving.set(entry=SERVED, files={"tests/tenant.sh": FAILING})
    code, data, err = review(run_cli, scene)
    assert (code, data["outcome"]) == (1, "fail"), err
    assert data["reason"] == "1 blocking finding in round 1, 1 confirmed by a failing test"
    blocking, minor = data["findings"]
    assert (blocking["state"], minor["state"]) == ("confirmed", "") and Path(blocking["test"]).read_text() == FAILING
    found = records.reviews("acme/widget", 7)[0]["findings"]
    assert [(f["outcome"], f["note"]) for f in found] == [("open", blocking["test"]), ("open", "")]
    body = scene.comments()[0]
    assert ("Confirmed: the test command fails on this head with the test claude-opus-5-5 wrote; commands.failures is "
            "not set, so no failing test is named: FAILED: delete has no tenant filter.") in body
    assert f"Failing test for finding {blocking['id']} (tests/tenant.sh)" in body and FAILING in body
    assert "confirmed by a failing test" in scene.statuses()[0]["description"]
    assert scene.repo.git("status", "--porcelain", "--untracked-files=no") == "" and "prove" not in scene.repo.git("worktree", "list")
    lines = [line.split(" ", 1)[1] for line in err.splitlines() if line[:4].isdigit() and "+00:00 " in line]
    at = lines.index("proving blocking finding 1 of 1")
    assert lines[at + 1:at + 3] == ["proof: asking a model to write a test", "proof: running the test command"], lines
    assert not [line for line in lines if "tenant" in line], "no finding text in a progress line"


def test_a_disputed_finding_does_not_block_and_is_dismissed_with_the_evidence(run_cli, scene, proving):
    proving.set(entry=SERVED, files={"tests/tenant.sh": "exit 0\n"})
    code, data, err = review(run_cli, scene)
    assert (code, data["outcome"], data["score"]) == (0, "pass", 0.9), err
    why = "the test claude-opus-5-5 wrote for it (tests/tenant.sh) passes on this head"
    assert (data["findings"][0]["state"], data["findings"][0]["why"]) == ("disputed", why)
    found = records.reviews("acme/widget", 7)[0]["findings"]
    assert [(f["outcome"], f["note"]) for f in found] == [("dismissed", f"disputed: {why}"), ("open", "")]
    assert f"Disputed, so it does not block: {why}." in scene.comments()[0]
    assert scene.statuses()[0]["state"] == "success"


@pytest.mark.parametrize("files, reply, code, said", [
    ({"tests/tenant.sh": "exit 0\n"}, "", 0, "Disputed, so it does not block: the test claude-opus-5-5 wrote for it "
                                             "(tests/tenant.sh) passes on this head."),
    ({}, "Plan limit: 96% used.\nREASON: The caller filters.", 0,
     "Disputed, so it does not block: claude-opus-5-5 wrote no test for it: The caller filters."),
    ({"tests/tenant.sh": FAILING}, "", 1, "Confirmed: the test command fails on this head"),
])
def test_the_terminal_says_what_came_of_a_blocking_finding_as_the_comment_does(run_cli, scene, proving, files, reply,
                                                                             code, said):
    proving.set(entry={**SERVED, "reply": reply}, files=files)
    ended, out, err = run_cli("review", "7", "--repo", scene.repo.path)
    line, = [line for line in out.splitlines() if line.startswith("  [blocking]")]
    assert ended == code and said in line, err
    assert said in scene.comments()[0] and "96%" not in out + scene.comments()[0]


def test_without_a_proof_a_blocking_finding_blocks_and_the_report_says_why(run_cli, scene, proving, monkeypatch):
    monkeypatch.setenv("CMEM_PUSH_ROUTER", str(scene.repo.path / "no-router"))
    code, data, err = review(run_cli, scene)
    assert (code, data["outcome"], data["findings"][0]["state"]) == (1, "fail", "unproven"), err
    note = records.reviews("acme/widget", 7)[0]["findings"][0]["note"]
    assert note.startswith("unproven: the model router was not found or cannot be run")
    assert "No proof was made: the model router was not found or cannot be run" in scene.comments()[0]
