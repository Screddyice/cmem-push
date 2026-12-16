"""Which checks on a commit are this tool's own scheduled jobs, and starting CI on a commit that has none."""
from types import SimpleNamespace

import pytest

from cmem_push import assets, decision, gh, workflows
from cmem_push.commands import stage
from fakes.stage_fakes import GREEN, hub  # noqa: F401

SLUG = "acme/widget"
OWN = ("to-staging.yml", "staging-to-production.yml")


def names(sha):
    return [check["name"] for check in workflows.checks_of_code(SLUG, sha)]


def test_the_files_it_knows_as_its_own_are_the_scheduled_ones_it_ships():
    for folder in (assets.ROOT / "templates" / "workflows", assets.ROOT / ".github" / "workflows"):
        assert sorted(path.name for path in folder.glob("*.yml") if "\n  schedule:" in path.read_text()) == sorted(OWN)
    assert sorted(workflows.OWN) == sorted(OWN)


@pytest.mark.parametrize("file", OWN)
@pytest.mark.parametrize("event", ("schedule", "workflow_dispatch"))
def test_a_scheduled_run_of_its_own_is_no_check_of_the_code(hub, file, event):
    sha = hub.tip("staging")
    hub.checks(sha, GREEN)
    hub.actions(sha, file, event)
    assert names(sha) == ["tests"]


@pytest.mark.parametrize("file, event", (
    ("ci.yml", "schedule"), ("ci.yml", "push"), ("other.yml", "schedule"),
    ("to-staging.yml", "pull_request"),  # a pull request may put anything in a file of that name
    ("to-staging.yml", "pull_request_target"), ("to-staging.yml", "push")))
def test_every_other_run_counts_whatever_its_job_is_called(hub, file, event):
    sha = hub.tip("staging")
    hub.checks(sha, [])
    hub.actions(sha, file, event, job="stage")
    assert names(sha) == ["stage"]


@pytest.mark.parametrize("change", (
    {"app": {"slug": "another-ci"}}, {"app": None}, {"id": 7}, {"details_url": None},
    {"details_url": "https://github.example/acme/widget/runs/101"}))
def test_a_check_that_only_claims_to_be_a_job_of_such_a_run_counts(hub, change):
    """A workflow may make a check run through the API, with any name and any link."""
    sha = hub.tip("staging")
    hub.checks(sha, [])
    real = hub.actions(sha, "to-staging.yml")
    hub.checks(sha, [{**real, "name": "made up", **change}])
    assert names(sha) == ["made up"]


def test_a_commit_with_nothing_but_its_own_runs_has_no_checks(hub):
    sha = hub.tip("staging")
    hub.checks(sha, [])
    hub.actions(sha, "to-staging.yml", conclusion="success")
    (found,) = decision.ask([decision.about_checks("abc", workflows.checks_of_code(SLUG, sha), [])])
    assert found["reasons"] == ["has no checks on abc"]


def test_runs_that_cannot_be_read_in_full_are_an_error_not_a_guess(fake_gh):
    fake_gh.rule(r"actions/runs", {"total_count": 2, "workflow_runs": [
        {"id": 1, "path": ".github/workflows/ci.yml", "event": "push"}]})
    with pytest.raises(gh.GhError, match="1 of 2"):
        workflows.on_commit(SLUG, "abc")


@pytest.mark.parametrize("answer", ({"message": "Not Found"}, [], {"workflow_runs": [{"id": 1}]},
                                    {"workflow_runs": [1]}))
def test_runs_in_a_shape_github_does_not_send_are_an_error(fake_gh, answer):
    fake_gh.rule(r"actions/runs", answer)
    with pytest.raises(gh.GhError, match="unexpected answer"):
        workflows.on_commit(SLUG, "abc")


def test_ci_is_started_once_and_a_run_that_shows_up_late_is_waited_for(hub):
    sha, waits = hub.tip("staging"), []
    assert workflows.start_ci(SLUG, "ci.yml", "staging", sha, sleep=waits.append) is True
    assert waits == [workflows.WAIT] * (workflows.ASKS - 1)
    assert workflows.start_ci(SLUG, "ci.yml", "staging", sha, sleep=waits.append) is False
    assert len(hub.calls(r"/dispatches --method POST -f ref=staging$")) == 1

    other = hub.tip("main")
    hub.set(actions_runs={})
    late = lambda _: hub.set(actions_runs={other: [{"id": 5, "path": ".github/workflows/ci.yml", "event": "push"}]})
    assert workflows.start_ci(SLUG, "ci.yml", "main", other, sleep=late) is False, "a push that does start CI is enough"
    assert len(hub.calls(r"/dispatches")) == 1


def test_a_run_of_another_workflow_is_not_ci(hub):
    sha = hub.tip("staging")
    hub.actions(sha, "to-staging.yml")
    assert workflows.start_ci(SLUG, "ci.yml", "staging", sha, sleep=lambda _: None) is True


def test_the_commit_that_got_the_run_is_the_one_github_lists_it_on(hub):
    sha, tip, waits = hub.tip("staging"), "f" * 40, []
    seen = lambda: workflows.ran_on(SLUG, "ci.yml", sha, lambda: tip, sleep=waits.append)
    assert seen() == "" and waits == [workflows.WAIT] * (workflows.ASKS - 1), "not listed yet is not started"
    hub.actions(tip, "ci.yml", "workflow_dispatch")
    assert seen() == tip
    hub.actions(sha, "ci.yml", "workflow_dispatch")
    assert seen() == sha and len(waits) == workflows.ASKS - 1


@pytest.mark.parametrize("ran_on, code, state", ((lambda *_: "", 0, "not seen"), (None, 3, "not seen")))
def test_a_start_no_run_is_seen_of_is_never_reported_as_started(monkeypatch, ran_on, code, state):
    def broken(*_):
        raise gh.GhError("HTTP 502")
    monkeypatch.setattr(workflows, "ran_on", ran_on or broken)
    found = {"base": "staging", "ci": {"workflow": "ci.yml", "sha": "a" * 40, "state": "started", "why": ""}}
    assert stage._see_ci(SimpleNamespace(slug=SLUG, repo="."), found) == code
    assert found["ci"]["state"] == state and (ran_on or "HTTP 502" in found["ci"]["why"])
