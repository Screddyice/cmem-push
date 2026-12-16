import pytest

from cmem_push import opening
from cmem_push.proof import Proof, Ran
from cmem_push.report import Report

URL = "https://github.com/acme/widget/pull/12"
KEY = "AKIA" + "ABCDEFGHIJKLMNOP"  # built here so this file never holds a line the gate would stop


@pytest.fixture
def branch(git_repo):
    """Two commits on feat; returns (base sha, head sha)."""
    base = git_repo.git("rev-parse", "HEAD")
    git_repo.git("checkout", "-q", "-b", "feat")
    git_repo.commit("src/app.py", "x = 1\n", "Show the right time zone\n\nBookings showed UTC.\nPeople missed calls.")
    return base, git_repo.commit("README.md", "# widget\n\nTimes are local.\n", "Say so in the README")


def pr(number=7, body="", head="feat", base="staging", **more):
    return {"number": number, "title": "Old title", "body": body, "url": f"https://github.com/acme/widget/pull/{number}",
            "headRefName": head, "baseRefName": base, "isDraft": False, "isCrossRepository": False, **more}


def test_the_title_and_the_reason_come_from_the_oldest_commit_unless_given(git_repo, branch):
    found = opening.commits(git_repo.path, *branch)
    assert [c["subject"] for c in found] == ["Show the right time zone", "Say so in the README"]
    assert found[0]["body"] == "Bookings showed UTC.\nPeople missed calls." and found[1]["body"] == ""
    assert opening.title(found) == "Show the right time zone" and opening.title(found, "fix: time zone") == "fix: time zone"
    assert opening.why(found) == "Bookings showed UTC.\nPeople missed calls." and opening.why(found, "Because.") == "Because."
    assert "--why" in opening.why(found[1:]), "nothing to say is said, not made up"
    assert opening.what(found) == "- Show the right time zone\n- Say so in the README" and opening.what(found, "Times.") == "Times."


def block(**more):
    ran = [Ran("lint", "", "skipped", why="no lint command is set"),
           Ran("test", "python3 -m pytest -q", "ok", 0, 12.34, "collected 3 items\n...\n3 passed in 0.1s\n")]
    given = {"what": "Bookings show local time.", "why": "They showed UTC.", "ran": ran,
             "proof": Proof("proved", "the changed tests failed on the base code, as they should", ["tests/test_tz.py"],
                            ran=Ran("red-first", "python3 -m pytest -q", "ok", 1, 1.0, "FAILED tests/test_tz.py::test_local\n")),
             "report": Report(warnings=["paths.protected: infra/x.tf"], sections={"size": "120 bytes in 2 files."}), **more}
    return opening.block(**given)


def test_the_block_says_what_why_and_how_it_was_tested_with_the_real_output():
    text = block()
    assert text.startswith(opening.START) and text.endswith(opening.END)
    order = [text.index(heading) for heading in ("## What changes", "## Why", "## How it was tested", "## Checks")]
    assert order == sorted(order) and "Bookings show local time." in text and "They showed UTC." in text
    assert "`python3 -m pytest -q`" in text and "passed in 12.3s" in text and "3 passed in 0.1s" in text
    assert "lint: no lint command is set" in text, "a command that did not run is never shown as passed"
    assert "FAILED tests/test_tz.py::test_local" in text and "failed on the base code" in text
    assert "120 bytes in 2 files." in text and "paths.protected: infra/x.tf" in text


def test_a_waived_proof_puts_the_reason_in_the_block():
    assert "No test proves this change: a workflow file" in block(proof=Proof("waived", "a workflow file"))
    assert "No test proves" not in block()


def test_known_and_flaky_failures_are_named():
    text = block(baseline={"known": ["test_old"], "passed_again": ["test_flaky"], "new": []})
    assert "also fail on the base" in text and "test_old" in text and "passed when run again" in text and "test_flaky" in text


def test_output_that_holds_a_secret_is_withheld():
    ran = [Ran("test", "make test", "ok", 0, 1.0, f"token={KEY}\n1 passed\n")]
    text = block(ran=ran)
    assert KEY not in text and "withheld" in text and "1 passed" not in text


def test_output_with_code_fences_cannot_break_out_of_its_own():
    text = block(ran=[Ran("test", "make test", "ok", 0, 1.0, "```\n# Not a heading\n````\n")])
    assert "\n`````\n```\n# Not a heading\n````\n`````" in text


def test_merge_replaces_only_the_marked_block():
    old = f"Hand-written intro.\n\n{opening.START}\nold block\n{opening.END}\n\nCloses ENG-1\n"
    assert opening.merge(old, block()) == f"Hand-written intro.\n\n{block()}\n\nCloses ENG-1\n"
    assert opening.merge("Just my words.\n", block()) == f"Just my words.\n\n{block()}"
    assert opening.merge("", block()) == block() and opening.merge(None, block()) == block()
    echoed = block(ran=[Ran("test", "t", "ok", 0, 1.0, f"{opening.END}\n")])
    assert opening.merge(f"Intro\n\n{echoed}\n\nOutro", block()) == f"Intro\n\n{block()}\n\nOutro", "a marker in output is inside the block"


def test_find_returns_the_open_pr_from_this_repos_branch(fake_gh):
    fake_gh.rule(r"pr list .*--head feat", [pr(3, isCrossRepository=True), pr(7)])
    assert opening.find("acme/widget", "feat")["number"] == 7
    assert "--state open" in fake_gh.calls("pr list")[0]["joined"]


def test_find_is_none_without_a_pr_and_blocked_when_it_cannot_tell_which(fake_gh):
    fake_gh.rule(r"pr list", [], times=1)
    assert opening.find("acme/widget", "feat") is None
    fake_gh.rule(r"pr list", [pr(7), pr(8, base="main")])
    assert opening.find("acme/widget", "feat", base="main")["number"] == 8
    with pytest.raises(Exception) as stopped:
        opening.find("acme/widget", "feat")
    assert stopped.value.exit_code == 3 and "#7" in str(stopped.value) and "#8" in str(stopped.value)


def test_publish_pushes_the_commit_and_opens_the_pr(git_repo, branch, fake_gh):
    fake_gh.rule(r"pr list", [])
    fake_gh.rule(r"pr create", URL + "\n")
    done = opening.publish(git_repo.path, git_repo.slug, "feat", branch[1], "staging", "Show the right time zone",
                           block(), draft=True)
    assert done == {"number": 12, "url": URL, "created": True, "draft": True, "retargeted": None, "readied": False}
    assert git_repo.git("ls-remote", "origin", "refs/heads/feat").split()[0] == branch[1]
    call = fake_gh.calls("pr create")[0]
    assert "--base staging --head feat --title Show the right time zone" in call["joined"] and "--draft" in call["argv"]
    assert call["stdin"] == block()


def test_publish_pushes_the_checked_commit_not_whatever_the_branch_is_now(git_repo, branch, fake_gh):
    fake_gh.rule(r"pr list", [])
    fake_gh.rule(r"pr create", URL + "\n")
    git_repo.commit("later.txt", "not checked\n", "a commit made while the tests ran")
    opening.publish(git_repo.path, git_repo.slug, "feat", branch[1], "staging", "T", block())
    assert git_repo.git("ls-remote", "origin", "refs/heads/feat").split()[0] == branch[1]
    assert "--draft" not in fake_gh.calls("pr create")[0]["argv"]


def test_publish_updates_the_pr_that_is_already_open_and_keeps_its_words(git_repo, branch, fake_gh):
    fake_gh.rule(r"pr list", [pr(7, body="My own intro.", isDraft=True)])
    fake_gh.rule(r"pr edit 7", "")
    done = opening.publish(git_repo.path, git_repo.slug, "feat", branch[1], "staging", "Show the right time zone", block())
    assert done == {"number": 7, "url": "https://github.com/acme/widget/pull/7", "created": False, "draft": True, "retargeted": None, "readied": False}
    assert fake_gh.calls("pr create") == []
    call = fake_gh.calls("pr edit")[0]
    assert call["stdin"] == f"My own intro.\n\n{block()}" and "--title" not in call["argv"], "a title someone edited is kept"
    opening.publish(git_repo.path, git_repo.slug, "feat", branch[1], "staging", "New title", block(), retitle=True)
    assert "--title New title" in fake_gh.calls("pr edit")[1]["joined"]


def test_publish_never_overwrites_a_branch_and_opens_nothing_when_the_push_fails(git_repo, branch, fake_gh):
    git_repo.git("push", "-q", "origin", "feat")
    git_repo.git("commit", "-q", "--amend", "-m", "Rewritten after the push")
    with pytest.raises(Exception) as stopped:
        opening.publish(git_repo.path, git_repo.slug, "feat", git_repo.git("rev-parse", "HEAD"), "staging", "T", block())
    assert stopped.value.exit_code == 3 and "never overwrites" in str(stopped.value)
    assert git_repo.git("ls-remote", "origin", "refs/heads/feat").split()[0] == branch[1]
    assert fake_gh.calls() == []


def test_publish_moves_an_open_pr_to_the_base_it_was_measured_against(git_repo, branch, fake_gh):
    fake_gh.rule(r"pr list", [pr(7, base="feat-part-1", isDraft=True)])
    fake_gh.rule(r"pr (edit|ready) 7", "")
    done = opening.publish(git_repo.path, git_repo.slug, "feat", branch[1], "staging", "T", block())
    assert done["retargeted"] == "feat-part-1" and done["number"] == 7 and done["draft"] is True
    assert [call["argv"][-2:] for call in fake_gh.calls("pr edit 7") if "--base" in call["argv"]] == [["--base", "staging"]]
    assert fake_gh.calls("pr ready") == []
    done = opening.publish(git_repo.path, git_repo.slug, "feat", branch[1], "staging", "T", block(), ready=True)
    assert done["draft"] is False and len(fake_gh.calls("pr ready 7")) == 1


def test_publish_updates_the_pr_into_this_base_when_the_branch_has_several(git_repo, branch, fake_gh):
    fake_gh.rule(r"pr list", [pr(7), pr(8, base="main")])
    fake_gh.rule(r"pr edit", "")
    done = opening.publish(git_repo.path, git_repo.slug, "feat", branch[1], "main", "T", block())
    assert done["number"] == 8 and done["retargeted"] is None and fake_gh.calls("pr edit 7") == []
    with pytest.raises(Exception) as stopped:
        opening.publish(git_repo.path, git_repo.slug, "feat", branch[1], "next", "T", block())
    assert stopped.value.exit_code == 3 and "#7" in str(stopped.value)
