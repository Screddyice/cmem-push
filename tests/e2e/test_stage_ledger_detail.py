"""What stage and promote leave in the ledger for `bench`: who started the run, and whether it found
anything to do. bench reads these names at the top level of the run's detail."""
from cmem_push import ledger
from fakes.stage_fakes import RED, hub, preflight  # noqa: F401

from test_promote_gates import promote, staged

SCHEDULED, BY_HAND = {"GITHUB_EVENT_NAME": "schedule"}, {"GITHUB_EVENT_NAME": ""}


def stage(run_cli, hub, *more, env=BY_HAND):
    return run_cli("stage", "--repo", hub.repo.path, *more, env=env)


def trigger(command):
    detail = ledger.last(command)["detail"]
    return {key: detail[key] for key in ("scheduled", "dry_run", "nothing_to_do") if key in detail}


def test_a_stage_run_says_who_started_it_and_whether_it_changed_anything(run_cli, hub):
    sha = hub.open(1)
    stage(run_cli, hub, "--dry-run")
    assert trigger("stage") == {"scheduled": False, "dry_run": True, "nothing_to_do": False}, "one would land"
    stage(run_cli, hub, env=SCHEDULED)
    assert trigger("stage") == {"scheduled": True, "dry_run": False, "nothing_to_do": False}
    hub.status(hub.tip("staging"), "cmem-push/staging", "success", "boss")
    stage(run_cli, hub, env=SCHEDULED)
    assert trigger("stage") == {"scheduled": True, "dry_run": False, "nothing_to_do": True}
    assert sha


def test_a_run_held_by_a_red_staging_branch_is_not_a_run_with_nothing_to_do(run_cli, hub):
    hub.checks(hub.tip("staging"), RED)
    assert stage(run_cli, hub, env=SCHEDULED)[0] == 1
    assert trigger("stage") == {"scheduled": True, "dry_run": False, "nothing_to_do": False}


def test_a_stage_run_that_was_refused_still_says_who_started_it(run_cli, hub):
    hub.set(user="guest", permissions={"guest": "read"})
    assert stage(run_cli, hub, env=SCHEDULED)[0] == 3
    assert trigger("stage") == {"scheduled": True, "dry_run": False}, "whether there was work was never found out"


def test_a_promote_run_says_the_same(run_cli, hub, preflight):
    assert promote(run_cli, hub)[0] == 0
    assert trigger("promote") == {"scheduled": True, "dry_run": False, "nothing_to_do": True}
    staged(hub)
    assert promote(run_cli, hub, "--dry-run", env=BY_HAND)[0] == 0
    assert trigger("promote") == {"scheduled": False, "dry_run": True, "nothing_to_do": False}
    assert promote(run_cli, hub)[0] == 0
    assert trigger("promote") == {"scheduled": True, "dry_run": False, "nothing_to_do": False}
