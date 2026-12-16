"""stage.ci_account: the account CI runs as is trusted for the statuses CI sets, and for nothing else."""
import json

import pytest

from cmem_push import config, decision, gh, staging
from test_stage_ready import SLUG, status

CI = "github-actions[bot]"
PERMISSION = r"^api repos/acme/widget/collaborators/{}/permission$"


@pytest.mark.parametrize("context", [staging.STAGING, staging.PREFLIGHT, staging.SIZE])
def test_the_ci_account_is_trusted_for_what_ci_sets_without_asking_github(fake_gh, context):
    trust = staging.Trust(SLUG, ci_account=CI)
    assert trust(CI, context) is True and trust("GitHub-Actions[bot]", context) is True
    assert fake_gh.calls() == []


@pytest.mark.parametrize("context", [staging.REVIEW, staging.INTEGRATION, "cmem-push/other", None])
def test_the_ci_account_is_never_trusted_for_a_review_even_when_github_calls_it_an_admin(fake_gh, context):
    fake_gh.rule(PERMISSION.format(r"github-actions\[bot\]"), {"permission": "admin"})
    trust = staging.Trust(SLUG, ["github-actions[bot]"], ci_account=CI)
    assert trust(CI, context) is False


def test_an_empty_ci_account_trusts_nobody_extra(fake_gh):
    fake_gh.rule(PERMISSION.format(r"github-actions\[bot\]"), stderr="gh: Not Found (HTTP 404)", code=1)
    for ci_account in ("", "   "):
        trust = staging.Trust(SLUG, ci_account=ci_account)
        assert trust(CI, staging.STAGING) is False and trust("", staging.STAGING) is False
        assert trust("   ", staging.STAGING) is False


def test_the_creator_login_github_reports_decides_not_what_a_status_says(fake_gh):
    """The description and the context are anyone's to write; only GitHub's creator login names the account."""
    fake_gh.rule(PERMISSION.format("mallory"), {"permission": "write"})
    fake_gh.rule(r"commits/c+/statuses", [
        {"context": staging.STAGING, "state": "success", "description": f"set by {CI}", "creator": {"login": "mallory"}},
        {"context": staging.STAGING, "state": "success", "description": "", "creator": None}])
    trust = staging.Trust(SLUG, ci_account=CI)
    found = staging.status_on(SLUG, "c" * 40, staging.STAGING, trust)
    assert found["state"] is None and found["ignored"] == ["mallory", ""]


def test_a_review_status_from_the_ci_account_does_not_count_and_one_for_staging_does():
    trust = staging.Trust(SLUG, ci_account=CI)
    statuses = [status(staging.REVIEW, creator=CI), status(staging.STAGING, creator=CI),
                status(staging.INTEGRATION, creator=CI)]
    review, combined, landed = decision.ask([decision.about_status("c" * 40, statuses, context, trust) for context in (
        staging.REVIEW, staging.INTEGRATION, staging.STAGING)])
    assert review["ignored"] == [CI] and combined["ignored"] == [CI] and landed["state"] == "success"


@pytest.mark.parametrize("name", ("../ci.yml", "ci", ".github/workflows/ci.yml", "-f.yml", "to-staging.yml", " "))
def test_stage_ci_workflow_must_be_the_file_name_of_a_workflow_that_is_not_our_own(git_repo, name):
    assert config.load(git_repo.path).stage.ci_workflow == ""
    (git_repo.path / config.FILE).write_text(json.dumps({"stage": {"ci_workflow": name}}))
    with pytest.raises(config.ConfigError, match='"stage.ci_workflow" must be'):
        config.load(git_repo.path)


def test_stage_ci_account_defaults_to_nobody_and_must_be_a_string(git_repo):
    assert config.load(git_repo.path).stage.ci_account == ""
    (git_repo.path / config.FILE).write_text(json.dumps({"stage": {"ci_account": ["bot"]}}))
    with pytest.raises(config.ConfigError, match='"stage.ci_account" must be a string'):
        config.load(git_repo.path)
