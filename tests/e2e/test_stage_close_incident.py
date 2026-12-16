"""An incident whose cause never goes away needs a way out that is not a database edit: an admin
closes it and says why."""
import json

from cmem_push import records
from fakes.stage_fakes import hub  # noqa: F401

SLUG = "acme/widget"


def close(run_cli, hub, *more):
    return run_cli("stage", "--repo", hub.repo.path, "--json", *more)


def incident(pr=1):
    records.add_pr_action(SLUG, pr, "a" * 40, "incident", note="landed on staging as abc, but something")


def test_an_admin_closes_an_incident_and_the_reason_is_kept(run_cli, hub):
    incident()
    hub.set(user="boss")
    code, out, err = close(run_cli, hub, "--close-incident", "1", "--why", "the contributor asked to keep it as it is")
    assert code == 0, err
    assert json.loads(out)["closed_incident"] == {"number": 1, "by": "boss",
                                                  "why": "the contributor asked to keep it as it is"}
    last = records.last_pr_action(SLUG, 1)
    assert (last["action"], last["sha"]) == ("landed", "a" * 40)
    assert last["note"] == "incident closed by boss: the contributor asked to keep it as it is"
    assert records.open_incidents(SLUG) == [] and "closed the incident on #1" in err
    assert hub.calls(r"^pr (list|merge|edit)") == [], "it closes the incident and does nothing else"


def test_write_access_is_not_enough(run_cli, hub):
    incident()
    code, out, err = close(run_cli, hub, "--close-incident", "1", "--why", "because")
    assert code == 3 and "only an admin of acme/widget may close an incident: ci has write" in err
    assert [row["pr"] for row in records.open_incidents(SLUG)] == [1]


def test_it_needs_a_reason_and_an_incident_that_is_open(run_cli, hub):
    incident()
    hub.set(user="boss")
    code, _, err = close(run_cli, hub, "--close-incident", "1")
    assert code == 2 and "--why" in err
    code, _, err = close(run_cli, hub, "--close-incident", "1", "--why", "   ")
    assert code == 2 and "--why" in err
    code, _, err = close(run_cli, hub, "--close-incident", "9", "--why", "because")
    assert code == 2 and "no open incident on #9" in err and "open: #1" in err
    assert [row["pr"] for row in records.open_incidents(SLUG)] == [1]


def test_a_closed_incident_is_not_taken_up_again_from_the_status_it_left(run_cli, hub):
    incident()
    hub.status(hub.tip("staging"), "cmem-push/staging", "failure", "boss", "incident on #1: something")
    hub.set(user="boss")
    assert close(run_cli, hub, "--close-incident", "1", "--why", "accepted")[0] == 0
    hub.open(2)
    code, out, _ = close(run_cli, hub)
    found = json.loads(out)
    assert code == 0 and found["incidents"] == [] and [pr["number"] for pr in found["landed"]] == [2]
