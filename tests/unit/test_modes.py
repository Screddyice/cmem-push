import pytest

from cmem_push import CmemError, gh, modes

SLUG = "acme/widget"
ASK = r"^api repos/acme/widget/collaborators/octo/permission$"
REFUSED = "gh: Must have push access to view collaborator permission. (HTTP 403)"
OWN = {"admin": False, "maintain": False, "push": False, "triage": False, "pull": True}


@pytest.mark.parametrize("permission, expected", [
    ("admin", "full"), ("maintain", "full"), ("write", "full"),
    ("triage", "advisory"), ("read", "advisory"), ("none", "advisory"),
])
def test_the_mode_follows_the_permission(fake_gh, permission, expected):
    fake_gh.rule(ASK, {"permission": permission})
    assert modes.mode(SLUG, "octo") == expected
    assert (modes.FULL, modes.ADVISORY) == ("full", "advisory") and len(fake_gh.calls()) == 1


@pytest.mark.parametrize("answer", [
    {"stdout": "", "stderr": "gh: connection reset", "code": 1},
    {"stdout": "", "stderr": "gh: Not Found (HTTP 404)", "code": 1},
    {"stdout": {"permission": "owner"}},
    {"stdout": {"permission": None}},
    {"stdout": {"role_name": "read"}},
    {"stdout": "not json"},
])
def test_a_permission_that_cannot_be_read_is_an_error_not_advisory(fake_gh, answer):
    fake_gh.rule(ASK, **answer)
    for call in (lambda: modes.mode(SLUG, "octo"), lambda: modes.require_full(SLUG, "octo", "stage")):
        with pytest.raises(CmemError) as caught:
            call()
        assert caught.value.exit_code == 3 and "needs write permission" not in str(caught.value)


@pytest.mark.parametrize("slug, actor", [(None, "octo"), ("", "octo"), (SLUG, ""), (SLUG, None)])
def test_no_repo_or_no_actor_is_an_error_before_gh_is_asked(fake_gh, slug, actor):
    with pytest.raises(CmemError) as caught:
        modes.mode(slug, actor)
    assert caught.value.exit_code == 3 and fake_gh.calls() == []


def test_require_full_passes_with_write_and_names_what_is_missing_without(fake_gh):
    fake_gh.rule(ASK, {"permission": "write"}, times=1)
    assert modes.require_full(SLUG, "octo", "stage") is None
    fake_gh.rule(ASK, {"permission": "read"})
    with pytest.raises(CmemError) as caught:
        modes.require_full(SLUG, "octo", "promote")
    message = str(caught.value)
    assert caught.value.exit_code == 3
    assert all(part in message for part in ("promote", "write permission", SLUG, "octo", "read", "Nothing was changed"))


@pytest.mark.parametrize("own, expected", [
    (OWN, "advisory"), ({**OWN, "triage": True}, "advisory"), ({**OWN, "pull": False}, "advisory"),
    ({**OWN, "push": True}, "full"), ({**OWN, "push": True, "maintain": True, "admin": True}, "full"),
])
def test_a_reader_refused_by_github_is_placed_by_what_the_repo_says_about_them(fake_gh, own, expected):
    """GitHub answers 403 on the collaborator call to anyone without push access, which is every
    contributor on someone else's repo. The repo's own answer about the signed-in account settles it."""
    fake_gh.rule(ASK, stderr=REFUSED, code=1)
    fake_gh.rule(r"^api user$", {"login": "Octo"})
    fake_gh.rule(r"^api repos/acme/widget$", {"permissions": own})
    assert modes.mode(SLUG, "octo") == expected


@pytest.mark.parametrize("user, repo", [
    ({"stdout": {"login": "someone-else"}}, {"stdout": {"permissions": OWN}}),  # the answer is about another account
    ({"stdout": "", "code": 1, "stderr": "gh: not signed in"}, {"stdout": {"permissions": OWN}}),
    ({"stdout": {"login": "octo"}}, {"stdout": "", "code": 1, "stderr": "gh: rate limit (HTTP 403)"}),
    ({"stdout": {"login": "octo"}}, {"stdout": {"name": "widget"}}),  # no permissions in the answer
    ({"stdout": {"login": "octo"}}, {"stdout": {"permissions": {"push": "yes"}}}),
    ({"stdout": {"login": "octo"}}, {"stdout": {"permissions": []}}),
    ({"stdout": {"login": "octo"}}, {"stdout": {"permissions": {}}}),
])
def test_a_refusal_that_cannot_be_settled_stays_an_error(fake_gh, user, repo):
    fake_gh.rule(ASK, stderr=REFUSED, code=1)
    fake_gh.rule(r"^api user$", **user)
    fake_gh.rule(r"^api repos/acme/widget$", **repo)
    with pytest.raises(gh.GhError) as caught:
        modes.mode(SLUG, "octo")
    assert caught.value.exit_code == 3


def test_require_full_refuses_a_reader_github_would_not_answer_for(fake_gh):
    fake_gh.rule(ASK, stderr=REFUSED, code=1)
    fake_gh.rule(r"^api user$", {"login": "octo"})
    fake_gh.rule(r"^api repos/acme/widget$", {"permissions": OWN})
    with pytest.raises(CmemError) as caught:
        modes.require_full(SLUG, "octo", "triage --apply")
    assert "triage --apply needs write permission" in str(caught.value) and "octo has read" in str(caught.value)


def test_only_a_403_refusal_is_settled_by_what_the_repo_says(fake_gh):
    fake_gh.rule(ASK, stderr="gh: Not Found (HTTP 404)", code=1)
    fake_gh.rule(r"^api user$", {"login": "octo"})
    fake_gh.rule(r"^api repos/acme/widget$", {"permissions": OWN})
    with pytest.raises(gh.GhError) as caught:
        modes.mode(SLUG, "octo")
    assert "404" in str(caught.value) and len(fake_gh.calls()) == 1
