"""What the GitHub wrapper refuses, and the answers it will not take at face value."""
import pytest

from cmem_push import gh

SLUG = "acme/widget"
SHA = "a1b2c3d4a1b2c3d4a1b2c3d4a1b2c3d4a1b2c3d4"


def test_a_get_with_fields_stays_a_get(fake_gh):
    """gh api turns a call with fields into a POST unless the method is named."""
    fake_gh.rule(r"^api ", [])
    gh.api("repos/acme/widget/pulls", fields={"state": "open"})
    assert fake_gh.calls()[0]["argv"] == ["api", "repos/acme/widget/pulls", "--method", "GET", "-f", "state=open"]


def test_pr_edit_sends_only_what_was_given_and_can_empty_the_body(fake_gh):
    fake_gh.rule(r"^pr edit 9 ")
    gh.pr_edit(SLUG, 9, title="Only the title")
    gh.pr_edit(SLUG, 9, body="")
    first, second = fake_gh.calls()
    assert first["argv"] == ["pr", "edit", "9", "--repo", SLUG, "--title", "Only the title"]
    assert second["argv"] == ["pr", "edit", "9", "--repo", SLUG, "--body-file", "-"] and second["stdin"] == ""


def test_a_status_description_is_cut_to_what_github_accepts(fake_gh):
    fake_gh.rule(r"^api repos/acme/widget/statuses/abc ", {"id": 1})
    gh.set_status(SLUG, "abc", "cmem-push/review", "failure", "x" * 200)
    assert fake_gh.calls()[0]["argv"][-1] == "description=" + "x" * 140


def test_pages_separated_by_newlines_are_joined_too(fake_gh):
    fake_gh.rule(r"/statuses", '[{"context": "one", "state": "success"}]\n\n [{"context": "two", "state": "error"}]\n')
    assert [(s["context"], s["state"]) for s in gh.statuses(SLUG, "abc")] == [("one", "success"), ("two", "error")]


def test_a_comment_from_a_deleted_account_or_without_a_body_is_kept(fake_gh):
    fake_gh.rule(r"/comments", [{"id": 3, "user": None, "body": None, "created_at": "t"}])
    assert gh.pr_comments(SLUG, 9) == [{"id": 3, "author": "", "body": "", "created_at": "t"}]


def test_pr_create_that_prints_no_url_is_a_failed_call(fake_gh):
    fake_gh.rule(r"^pr create ", "\n")
    with pytest.raises(gh.GhError) as caught:
        gh.pr_create(SLUG, "staging", "feat", "Add a thing", "what and why")
    assert "URL" in str(caught.value)


def test_an_answer_in_an_unexpected_shape_is_a_gh_error_not_a_crash(fake_gh):
    fake_gh.rule(r"/check-runs", {"message": "Not Found"})
    fake_gh.rule(r"/statuses", [{"id": 1}])
    fake_gh.rule(r"/permission", {"message": "Not Found"})
    for call in (lambda: gh.check_runs(SLUG, "abc"), lambda: gh.statuses(SLUG, "abc"),
                 lambda: gh.permission(SLUG, "octo")):
        with pytest.raises(gh.GhError) as caught:
            call()
        assert "unexpected" in str(caught.value)


def test_a_pr_list_or_comment_list_that_is_not_a_list_is_a_gh_error(fake_gh):
    fake_gh.rule(r"^pr list ", {"message": "Not Found"})
    fake_gh.rule(r"/comments", {"message": "Not Found"})
    for call in (lambda: gh.pr_list(SLUG), lambda: gh.pr_comments(SLUG, 9)):
        with pytest.raises(gh.GhError) as caught:
            call()
        assert "unexpected" in str(caught.value)


@pytest.mark.parametrize("call", [
    lambda: gh.permission(SLUG, "../../orgs/acme"),
    lambda: gh.permission("acme/widget/../other", "octo"),
    lambda: gh.statuses(SLUG, "abc/../../pulls"),
    lambda: gh.check_runs(SLUG, "abc?per_page=1"),
    lambda: gh.pr_comments(SLUG, "9/../10"),
    lambda: gh.set_status(SLUG, "abc/..", "cmem-push/review", "success"),
])
def test_a_value_that_would_point_the_api_path_somewhere_else_is_refused(fake_gh, call):
    with pytest.raises(gh.GhError) as caught:
        call()
    assert "refusing" in str(caught.value) and fake_gh.calls() == []


def test_every_reader_turns_an_unexpected_shape_into_a_gh_error(fake_gh):
    fake_gh.rule(r"/comments", [{"body": "no id"}])
    fake_gh.rule(r"^pr view 7 .*--json labels", {"labels": [{"color": "red"}]})
    fake_gh.rule(r"^pr view 7 .*--json mergeable", {})
    fake_gh.rule(r"^api user$", {"message": "Bad credentials"})
    fake_gh.rule(r"^api repos/acme/widget$", {"message": "Not Found"})
    for call in (lambda: gh.pr_comments(SLUG, 9), lambda: gh.pr_labels(SLUG, 7), lambda: gh.pr_mergeable(SLUG, 7),
                 gh.current_user, lambda: gh.default_branch(SLUG)):
        with pytest.raises(gh.GhError) as caught:
            call()
        assert "unexpected" in str(caught.value)


@pytest.mark.parametrize("slug", ["--help", "-Rother/repo", "acme", "acme/widget/extra", "acme/../other", ""])
def test_every_pr_call_refuses_a_repo_that_is_not_owner_slash_name(fake_gh, slug):
    calls = (lambda: gh.pr_view(slug, 7), lambda: gh.pr_list(slug), lambda: gh.pr_edit(slug, 7, title="t"),
             lambda: gh.pr_create(slug, "staging", "feat/x", "t", "b"), lambda: gh.pr_comment(slug, 7, "b"),
             lambda: gh.pr_merge(slug, 7, SHA))
    for call in calls:
        with pytest.raises(gh.GhError):
            call()
    assert fake_gh.calls() == []


@pytest.mark.parametrize("branch", ["--output=x", "-b", "two words", "line\nbreak"])
def test_a_base_or_head_gh_could_read_as_a_flag_is_refused(fake_gh, branch):
    for call in (lambda: gh.pr_list(SLUG, base=branch), lambda: gh.pr_list(SLUG, head=branch),
                 lambda: gh.pr_create(SLUG, branch, "feat/x", "t", "b"),
                 lambda: gh.pr_create(SLUG, "staging", branch, "t", "b")):
        with pytest.raises(gh.GhError):
            call()
    assert fake_gh.calls() == []


def test_a_null_comment_list_is_an_error_not_no_comments(fake_gh):
    fake_gh.rule(r"/comments", "null")
    with pytest.raises(gh.GhError) as caught:
        gh.pr_comments(SLUG, 9)
    assert "unexpected" in str(caught.value)


def test_a_pr_url_in_capitals_is_still_a_url(fake_gh):
    fake_gh.rule(r"^pr create", "HTTPS://github.com/acme/widget/pull/3\n")
    assert gh.pr_create(SLUG, "staging", "feat/x", "t", "b").endswith("/pull/3")


@pytest.mark.parametrize("sha", ["--admin", "-", "main", "abc 123", "HEAD~1", "a", "abc1234"])
def test_merge_refuses_a_head_that_is_not_a_commit_id(fake_gh, sha):
    with pytest.raises(gh.GhError):
        gh.pr_merge(SLUG, 9, sha)
    assert fake_gh.calls() == []


@pytest.mark.parametrize("title", ["--draft", "-R other/repo", "", "  "])
def test_a_title_gh_could_read_as_a_flag_is_refused(fake_gh, title):
    for call in (lambda: gh.pr_create(SLUG, "staging", "feat/x", title, "b"), lambda: gh.pr_edit(SLUG, 9, title=title)):
        with pytest.raises(gh.GhError):
            call()
    assert fake_gh.calls() == []


def test_list_refuses_a_state_gh_does_not_have(fake_gh):
    with pytest.raises(gh.GhError):
        gh.pr_list(SLUG, state="--web")
    assert fake_gh.calls() == []


@pytest.mark.parametrize("path", ["--method=DELETE", "repos/acme/widget/../../user", "repos/acme/widget pulls",
                                  "https://example.invalid/x", ""])
def test_api_refuses_a_path_that_is_not_a_plain_api_path(fake_gh, path):
    with pytest.raises(gh.GhError):
        gh.api(path)
    assert fake_gh.calls() == []


@pytest.mark.parametrize("head", ["someone:main", "feat~1", "feat^", "a..b"])
def test_a_head_or_base_that_names_another_repo_or_a_revision_is_refused(fake_gh, head):
    for call in (lambda: gh.pr_create(SLUG, "staging", head, "t", "b"), lambda: gh.pr_list(SLUG, head=head),
                 lambda: gh.pr_create(SLUG, head, "feat/x", "t", "b")):
        with pytest.raises(gh.GhError):
            call()
    assert fake_gh.calls() == []


def test_a_mergeable_state_or_default_branch_that_is_not_text_is_an_error(fake_gh):
    fake_gh.rule(r"^pr view 7 .*--json mergeable", {"mergeable": None})
    fake_gh.rule(r"^api repos/acme/widget$", {"default_branch": None})
    for call in (lambda: gh.pr_mergeable(SLUG, 7), lambda: gh.default_branch(SLUG)):
        with pytest.raises(gh.GhError) as caught:
            call()
        assert "unexpected" in str(caught.value)


def test_an_empty_base_or_head_is_refused_not_dropped(fake_gh):
    """Dropping the filter would list every open PR to a caller that meant one branch."""
    for call in (lambda: gh.pr_list(SLUG, base=""), lambda: gh.pr_list(SLUG, head="")):
        with pytest.raises(gh.GhError):
            call()
    assert fake_gh.calls() == []


@pytest.mark.parametrize("ref", ["7 8", "7\n--admin", " "])
def test_a_pr_reference_with_whitespace_is_refused(fake_gh, ref):
    with pytest.raises(gh.GhError):
        gh.pr_view(SLUG, ref)
    assert fake_gh.calls() == []


@pytest.mark.parametrize("answer", [{"permission": None}, {"permission": 3}, {"permission": "owner-ish"}])
def test_a_permission_gh_does_not_have_is_an_error(fake_gh, answer):
    fake_gh.rule(r"/collaborators/", answer)
    with pytest.raises(gh.GhError):
        gh.permission(SLUG, "octocat")


@pytest.mark.parametrize("answer", ["[]", "[1, 2]", '"oops"', '{"total_count": 0}'])
def test_check_runs_in_a_shape_github_does_not_send_are_an_error_not_no_checks(fake_gh, answer):
    fake_gh.rule(r"/check-runs", answer)
    with pytest.raises(gh.GhError) as caught:
        gh.check_runs(SLUG, "abc")
    assert "unexpected" in str(caught.value)


@pytest.mark.parametrize("context", ["", "  ", "cmem-push/review\nstate=success", "a\tb"])
def test_a_status_name_that_is_empty_or_holds_a_line_break_is_refused(fake_gh, context):
    with pytest.raises(gh.GhError):
        gh.set_status(SLUG, "abc", context, "success", "fine")
    assert fake_gh.calls() == []


def test_a_status_description_is_sent_as_one_line(fake_gh):
    fake_gh.rule(r"/statuses/", {})
    gh.set_status(SLUG, "abc", "cmem-push/review", "success", "score 0.91\nsecond line")
    sent = " ".join(fake_gh.calls(r"/statuses/")[0]["argv"])
    assert "description=score 0.91 second line" in sent


def test_fewer_check_runs_than_github_counted_is_an_error(fake_gh):
    """A page lost on the way would otherwise hide a failing check."""
    fake_gh.rule(r"/check-runs", {"total_count": 3, "check_runs": [
        {"name": "a", "status": "completed", "conclusion": "success"},
        {"name": "b", "status": "completed", "conclusion": "success"}]})
    with pytest.raises(gh.GhError) as caught:
        gh.check_runs(SLUG, "abc")
    assert "2 of 3" in str(caught.value)


@pytest.mark.parametrize("fields", ["--help", "-R other/repo", "number, title", "", "number;rm"])
def test_the_field_list_is_checked_before_it_reaches_gh(fake_gh, fields):
    for call in (lambda: gh.pr_view(SLUG, 7, fields), lambda: gh.pr_list(SLUG, fields=fields)):
        with pytest.raises(gh.GhError):
            call()
    assert fake_gh.calls() == []
