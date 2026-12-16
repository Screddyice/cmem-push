import pytest

from cmem_push import gh

SLUG = "acme/widget"
SHA = "a1b2c3d4a1b2c3d4a1b2c3d4a1b2c3d4a1b2c3d4"


def test_current_user_and_default_branch(fake_gh):
    fake_gh.rule(r"^api user$", {"login": "octo"})
    fake_gh.rule(r"^api repos/acme/widget$", {"default_branch": "trunk"})
    assert gh.current_user() == "octo"
    assert gh.default_branch(SLUG) == "trunk"


def test_missing_gh_is_blocked(monkeypatch, tmp_path):
    monkeypatch.setenv("CMEM_PUSH_GH", str(tmp_path / "no-gh"))
    with pytest.raises(gh.GhError) as caught:
        gh.current_user()
    assert caught.value.missing and caught.value.exit_code == 3


def test_a_failed_call_is_not_reported_as_missing(fake_gh):
    fake_gh.rule(r"^api user$", stderr="HTTP 401: Bad credentials", code=1)
    with pytest.raises(gh.GhError) as caught:
        gh.current_user()
    assert not caught.value.missing and caught.value.code == 1
    assert "Bad credentials" in str(caught.value) and caught.value.exit_code == 3


def test_output_that_is_not_json_is_a_failed_call(fake_gh):
    fake_gh.rule(r"^api user$", "<html>")
    with pytest.raises(gh.GhError) as caught:
        gh.current_user()
    assert not caught.value.missing


def test_a_rule_with_times_answers_differently_later(fake_gh):
    fake_gh.rule(r"pr view 7 ", {"mergeable": "UNKNOWN"}, times=1)
    fake_gh.rule(r"pr view 7 ", {"mergeable": "MERGEABLE"})
    assert [gh.pr_mergeable(SLUG, 7), gh.pr_mergeable(SLUG, 7)] == ["UNKNOWN", "MERGEABLE"]
    assert [call["rule"] for call in fake_gh.calls()] == [0, 1]


def test_pr_view_list_and_labels(fake_gh):
    pr = {"number": 7, "headRefOid": "abc", "labels": [{"name": "hold"}, {"name": "bug"}]}
    fake_gh.rule(r"^pr view 7 --repo acme/widget --json \S+$", pr)
    fake_gh.rule(r"^pr list --repo acme/widget --state open --base staging --json \S+ --limit \d+$", [pr])
    fake_gh.rule(r"^pr list .*--head feat ", [])
    assert gh.pr_view(SLUG, 7)["headRefOid"] == "abc"
    assert gh.pr_labels(SLUG, 7) == ["hold", "bug"]
    assert gh.pr_list(SLUG, base="staging") == [pr]
    assert gh.pr_list(SLUG, head="feat") == []


def test_a_pr_list_that_hit_the_limit_is_an_error_not_a_short_list(fake_gh, monkeypatch):
    monkeypatch.setattr(gh, "PR_LIMIT", 2)
    fake_gh.rule(r"^pr list .*--limit 2$", [{"number": 1}, {"number": 2}])
    with pytest.raises(gh.GhError) as caught:
        gh.pr_list(SLUG, base="staging")
    assert "2" in str(caught.value) and caught.value.exit_code == 3


def test_pr_create_edit_comment_send_the_body_on_stdin(fake_gh):
    fake_gh.rule(r"^pr create ", "https://github.com/acme/widget/pull/9\n")
    fake_gh.rule(r"^pr (edit|comment) 9 ")
    url = gh.pr_create(SLUG, "staging", "feat", "Add a thing", "what and why", draft=True)
    gh.pr_edit(SLUG, 9, title="Better title", body="new body")
    gh.pr_comment(SLUG, 9, "looks good")
    created, edited, commented = fake_gh.calls()
    assert url == "https://github.com/acme/widget/pull/9"
    assert created["argv"] == ["pr", "create", "--repo", SLUG, "--base", "staging", "--head", "feat",
                               "--title", "Add a thing", "--body-file", "-", "--draft"]
    assert created["stdin"] == "what and why"
    assert edited["argv"] == ["pr", "edit", "9", "--repo", SLUG, "--title", "Better title", "--body-file", "-"]
    assert edited["stdin"] == "new body"
    assert commented["argv"] == ["pr", "comment", "9", "--repo", SLUG, "--body-file", "-"]
    assert commented["stdin"] == "looks good"


def test_pr_merge_always_pins_the_head_sha(fake_gh):
    fake_gh.rule(r"^pr merge ")
    gh.pr_merge(SLUG, 9, SHA, "rebase")
    gh.pr_merge(SLUG, 9, SHA)
    assert [call["argv"][2:] for call in fake_gh.calls()] == [
        ["9", "--repo", SLUG, "--rebase", "--match-head-commit", SHA],
        ["9", "--repo", SLUG, "--squash", "--match-head-commit", SHA]]
    with pytest.raises(ValueError):
        gh.pr_merge(SLUG, 9, SHA, "fast")
    for unpinned in ((SLUG, 9), (SLUG, 9, ""), (SLUG, 9, None)):
        with pytest.raises((TypeError, ValueError)):
            gh.pr_merge(*unpinned)
    assert len(fake_gh.calls()) == 2


def test_pr_comments_joins_pages(fake_gh):
    page = '[{"id": %d, "user": {"login": "octo"}, "body": "b%d", "created_at": "t"}]'
    fake_gh.rule(r"^api repos/acme/widget/issues/9/comments --paginate$", page % (1, 1) + page % (2, 2))
    assert gh.pr_comments(SLUG, 9) == [
        {"id": 1, "author": "octo", "body": "b1", "created_at": "t"},
        {"id": 2, "author": "octo", "body": "b2", "created_at": "t"}]


def test_check_runs_and_statuses_for_a_sha(fake_gh):
    fake_gh.rule(r"^api repos/acme/widget/commits/abc/check-runs\?per_page=100 --paginate$", {"check_runs": [
        {"name": "test", "status": "completed", "conclusion": "success", "id": 1}]})
    fake_gh.rule(r"^api repos/acme/widget/commits/abc/statuses\?per_page=100 --paginate$", [
        {"context": "cmem-push/review", "state": "success", "description": "score 0.91",
         "creator": {"login": "octo"}, "created_at": "t2", "id": 5},
        {"context": "cmem-push/review", "state": "pending", "description": None, "creator": None,
         "created_at": "t1"}])
    assert gh.check_runs(SLUG, "abc") == [{"name": "test", "status": "completed", "conclusion": "success"}]
    assert gh.statuses(SLUG, "abc") == [
        {"context": "cmem-push/review", "state": "success", "description": "score 0.91", "creator": "octo",
         "created_at": "t2"},
        {"context": "cmem-push/review", "state": "pending", "description": "", "creator": "",
         "created_at": "t1"}]


def test_check_runs_and_statuses_past_the_first_page_are_not_dropped(fake_gh):
    run = '{"total_count": 2, "check_runs": [{"name": "%s", "status": "completed", "conclusion": "%s"}]}'
    status = '[{"context": "%s", "state": "success", "creator": {"login": "octo"}, "created_at": "t"}]'
    fake_gh.rule(r"/commits/abc/check-runs", run % ("test", "success") + run % ("e2e", "failure"))
    fake_gh.rule(r"/commits/abc/statuses", status % "one" + status % "two")
    assert [(r["name"], r["conclusion"]) for r in gh.check_runs(SLUG, "abc")] == [
        ("test", "success"), ("e2e", "failure")]
    assert [s["context"] for s in gh.statuses(SLUG, "abc")] == ["one", "two"]


def test_set_status_posts_the_fields(fake_gh):
    fake_gh.rule(r"^api repos/acme/widget/statuses/abc --method POST ", {"id": 1})
    gh.set_status(SLUG, "abc", "cmem-push/review", "success", "score 0.91")
    assert fake_gh.calls()[0]["argv"][4:] == ["-f", "state=success", "-f", "context=cmem-push/review",
                                              "-f", "description=score 0.91"]
    with pytest.raises(ValueError):
        gh.set_status(SLUG, "abc", "cmem-push/review", "green")


def test_permission_of_a_login(fake_gh):
    fake_gh.rule(r"^api repos/acme/widget/collaborators/octo/permission$", {"permission": "admin"})
    assert gh.permission(SLUG, "octo") == "admin"


def test_generic_api_sends_typed_fields(fake_gh):
    fake_gh.rule(r"^api repos/acme/widget/labels ", {"name": "hold"})
    assert gh.api("repos/acme/widget/labels", "POST", {"name": "hold", "n": 3, "on": True}) == {"name": "hold"}
    assert fake_gh.calls()[0]["argv"] == ["api", "repos/acme/widget/labels", "--method", "POST",
                                          "-f", "name=hold", "-F", "n=3", "-F", "on=true"]


def test_generic_api_refuses_a_list_or_object_field(fake_gh):
    fake_gh.rule(r"^api ", {})
    with pytest.raises(ValueError):
        gh.api("repos/acme/widget/labels", "POST", {"names": ["a", "b"]})
    assert fake_gh.calls() == []


def test_an_unmatched_call_fails_loudly(fake_gh):
    with pytest.raises(gh.GhError) as caught:
        gh.permission(SLUG, "octo")
    assert "no rule matches" in str(caught.value)


def test_no_output_where_json_was_expected_is_a_failed_call_not_an_empty_answer(fake_gh):
    """A gh that exits 0 and prints nothing has not said "no PRs" or "no statuses"."""
    fake_gh.rule(r"^pr list ", "")
    fake_gh.rule(r"/statuses", "  \n")
    fake_gh.rule(r"/check-runs", "")
    fake_gh.rule(r"/comments", "")
    for call in (lambda: gh.pr_list(SLUG, base="staging"), lambda: gh.statuses(SLUG, "abc"),
                 lambda: gh.check_runs(SLUG, "abc"), lambda: gh.pr_comments(SLUG, 9)):
        with pytest.raises(gh.GhError) as caught:
            call()
        assert "nothing" in str(caught.value) and caught.value.exit_code == 3


def test_an_empty_list_from_gh_is_still_an_empty_answer(fake_gh):
    fake_gh.rule(r"^pr list ", [])
    fake_gh.rule(r"/statuses|/comments", "[]")
    assert gh.pr_list(SLUG) == [] and gh.statuses(SLUG, "abc") == [] and gh.pr_comments(SLUG, 9) == []


@pytest.mark.parametrize("ref", ["--admin", "-R", "", None])
def test_a_pr_ref_gh_would_read_as_a_flag_is_refused(fake_gh, ref):
    """gh pr merge --admin would merge the current branch's PR past its protections."""
    fake_gh.rule(r"^pr ", {"labels": [], "mergeable": "MERGEABLE"})
    for call in (lambda: gh.pr_view(SLUG, ref), lambda: gh.pr_merge(SLUG, ref, SHA),
                 lambda: gh.pr_edit(SLUG, ref, title="t"), lambda: gh.pr_comment(SLUG, ref, "hi"),
                 lambda: gh.pr_labels(SLUG, ref), lambda: gh.pr_mergeable(SLUG, ref)):
        with pytest.raises(gh.GhError) as caught:
            call()
        assert caught.value.exit_code == 3
    assert fake_gh.calls() == []


def test_a_gh_that_hangs_is_a_failed_call_not_a_hang(monkeypatch, tmp_path):
    stuck = tmp_path / "stuck-gh"
    stuck.write_text("#!/bin/sh\nsleep 30\n")
    stuck.chmod(0o755)
    monkeypatch.setenv("CMEM_PUSH_GH", str(stuck))
    monkeypatch.setattr(gh, "TIMEOUT", 0.3)
    with pytest.raises(gh.GhError) as caught:
        gh.current_user()
    assert "timed out" in str(caught.value) and not caught.value.missing and caught.value.exit_code == 3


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
