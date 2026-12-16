"""Who may promote: the schedule on its own, a person only as an admin who says --manual."""
from fakes.stage_fakes import hub, preflight  # noqa: F401

from test_promote_gates import promote, staged


def test_outside_the_schedule_a_run_has_to_say_manual(run_cli, hub, preflight):
    before = hub.tip("main")
    staged(hub)
    code, found, err = promote(run_cli, hub, env={})
    assert code == 3 and hub.tip("main") == before and preflight.asked() == []
    assert "promote runs on the schedule. To promote by hand, an admin runs it with --manual" in err


def test_a_manual_run_is_for_an_admin(run_cli, hub, preflight):
    before, sha = hub.tip("main"), staged(hub)
    code, _, err = promote(run_cli, hub, "--manual", env={})
    assert code == 3 and hub.tip("main") == before
    assert "a manual promotion is for an admin of acme/widget: ci has write. Nothing was changed." in err
    hub.set(user="boss")
    code, found, err = promote(run_cli, hub, "--manual", env={})
    assert code == 0 and hub.tip("main") == sha and found["manual"] is True, err


def test_an_account_that_may_only_read_cannot_promote_even_on_the_schedule(run_cli, hub, preflight):
    before = hub.tip("main")
    staged(hub)
    hub.set(user="guest", permissions={"boss": "admin", "guest": "read"})
    code, _, err = promote(run_cli, hub)
    assert code == 3 and hub.tip("main") == before
    assert "promote needs write permission on acme/widget: guest has read. Nothing was changed." in err
    code, found, _ = promote(run_cli, hub, "--dry-run", env={})
    assert code == 0 and found["would_promote"]["commits"] == 1, "a dry run is open to readers"
