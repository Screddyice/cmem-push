"""After production moved: the production deploy, its smoke check and promote.after, in the same run and
on the promoted commit, and what the next run does when one of them failed."""
import json

import pytest

from cmem_push import ledger
from fakes.stage_fakes import hub, preflight  # noqa: F401

from test_promote_gates import promote, staged


@pytest.fixture
def log(tmp_path):
    return tmp_path / "log"


def configure(hub, deploy="", smoke="", after=""):
    (hub.repo.path / ".cmem-push.json").write_text(json.dumps(
        {"deploy": {"production": deploy, "smoke": {"production": smoke}}, "promote": {"tag": "", "after": after}}))


def said(log):
    return log.read_text().split() if log.exists() else []


def test_deploy_smoke_and_after_run_in_order_on_the_promoted_commit(run_cli, hub, preflight, log):
    line = "echo {}:$(git rev-parse HEAD):$(ls feature.txt) >> " + str(log)
    configure(hub, line.format("deploy"), line.format("smoke"), line.format("after") + "; echo 'publish the release'")
    sha = staged(hub)
    code, found, err = promote(run_cli, hub)
    assert code == 0, err
    assert said(log) == [f"{name}:{sha}:feature.txt" for name in ("deploy", "smoke", "after")]
    assert found["ran"] == ["deploy.production", "deploy.smoke.production", "promote.after"] and found["failed"] == []
    assert "ran: deploy.production, deploy.smoke.production, promote.after" in err
    assert found["after"] == "publish the release" and "publish the release" in err, "a reminder nobody sees is none"
    assert ledger.last("promote")["detail"]["deployed"] == {"sha": sha, "ok": True}
    assert hub.repo.git("status", "--porcelain") == "?? .cmem-push.json"


def test_a_failed_smoke_check_fails_the_run_and_says_production_did_move(run_cli, hub, preflight, log):
    configure(hub, f"echo deploy >> {log}", "echo '503 from production'; exit 1", f"echo after >> {log}")
    sha = staged(hub)
    code, found, err = promote(run_cli, hub)
    assert code == 1 and hub.tip("main") == sha and said(log) == ["deploy"], "promote.after is for a good promotion"
    assert found["failed"] == ["deploy.smoke.production failed: 503 from production"]
    assert "production moved, but deploy.smoke.production failed: 503 from production" in err


def test_a_deploy_that_could_not_run_is_blocked(run_cli, hub, preflight):
    configure(hub, "echo 'sh: flyctl: command not found' >&2; exit 127")
    sha = staged(hub)
    code, found, err = promote(run_cli, hub)
    assert code == 3 and hub.tip("main") == sha
    assert "production moved, but deploy.production could not run: the deploy.production command was not found" in err


def test_the_next_run_finishes_a_promotion_that_was_left_undone(run_cli, hub, preflight, log):
    configure(hub, f"echo deploy >> {log}; test -e {log}.fixed", f"echo smoke >> {log}")
    sha = staged(hub)
    assert promote(run_cli, hub)[0] == 1 and said(log) == ["deploy"]
    code, found, err = promote(run_cli, hub, "--dry-run")
    assert code == 0 and found["would_run"] == ["deploy.production", "deploy.smoke.production"]
    assert said(log) == ["deploy"] and f"the promotion to {sha[:8]} was not finished" in err
    log.with_name("log.fixed").write_text("")
    code, found, err = promote(run_cli, hub)
    assert code == 0 and said(log) == ["deploy", "deploy", "smoke"], err
    assert found["nothing"] == "" and found["promoted"] is None and len(preflight.asked()) == 1
    assert ledger.last("promote")["detail"]["nothing_to_do"] is False
    code, found, err = promote(run_cli, hub)
    assert code == 0 and "nothing to promote" in err and said(log) == ["deploy", "deploy", "smoke"]


def test_a_push_whose_outcome_was_lost_is_finished_by_the_next_run(run_cli, hub, preflight, log):
    """The push reports an error, and production turns out to have moved all the same."""
    configure(hub, f"echo deploy >> {log}")
    sha = staged(hub)
    hook = hub.repo.origin / "hooks" / "pre-receive"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    assert promote(run_cli, hub)[0] == 3 and said(log) == []
    hook.unlink()
    hub.repo.git("push", "-q", "origin", f"{sha}:refs/heads/main")
    code, found, err = promote(run_cli, hub)
    assert code == 0 and said(log) == ["deploy"] and found["ran"] == ["deploy.production"], err


def test_a_dry_run_names_the_commands_and_runs_none(run_cli, hub, preflight, log):
    configure(hub, f"echo deploy >> {log}", "", f"echo after >> {log}")
    staged(hub)
    code, found, _ = promote(run_cli, hub, "--dry-run", env={})
    assert code == 0 and found["would_run"] == ["deploy.production", "promote.after"] and not log.exists()
