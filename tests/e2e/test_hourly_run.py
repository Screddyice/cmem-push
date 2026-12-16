"""The hourly run as the system starts it: its own process, with stand-ins for resolve and review."""
import os
import signal
import time

import pytest

from cmem_push import hourly, records
from fakes.hourly_fakes import tool  # noqa: F401

HEAD = "a" * 40
MAY = r"repos/acme/widget/collaborators/octo/permission"


@pytest.fixture
def hub(fake_gh):
    """gh for someone who may write. hub(pulls) sets the open pull requests."""
    fake_gh.rule(r"^api user$", {"login": "octo"})
    fake_gh.rule(MAY, {"permission": "admin", "role_name": "admin"})

    def pulls(*found):
        fake_gh.rule(r"^pr list", list(found), first=True)
    pulls()
    return pulls


def pull(number, **more):
    return {"number": number, "isDraft": False, "isCrossRepository": False, "headRefOid": HEAD,
            "mergeable": "MERGEABLE", **more}


def review(tool):
    return ["review", "--all", "--repo", str(tool.repo.path), "--json"]


def resolve(tool, number):
    return ["resolve", "--pr", str(number), "--push", "--repo", str(tool.repo.path), "--json"]


def wait_for(path, seconds=60):
    end = time.monotonic() + seconds
    while not (path.exists() and path.read_text()):
        assert time.monotonic() < end, f"{path} never appeared"
        time.sleep(0.05)
    return int(path.read_text())


def test_it_resolves_what_needs_it_on_our_own_branches_then_reviews_everything(tool, hub):
    hub(pull(4, mergeable="CONFLICTING"), pull(5), pull(6, mergeable="CONFLICTING", isCrossRepository=True),
        pull(7, mergeable="CONFLICTING", isDraft=True))
    code, said = tool.run()
    assert code == 0, said
    assert tool.ran() == [resolve(tool, 4), review(tool)], "not a clean one, a contributor's or a draft"
    assert "#4: it conflicts with the base" in said


def test_what_it_starts_knows_it_is_scheduled_and_starts_no_jury_of_its_own(tool, hub):
    """A model that finishes a pull request would set off the jury's own hook on every answer, inside a
    run that is reviewed anyway: that is the loop this keeps out."""
    tool.run()
    assert [call["env"] for call in tool.calls()] == [{"CMEM_PUSH_SCHEDULED": "1", "LLMJURY_CROSS_REVIEW": "off"}]


def test_a_build_without_resolve_still_reviews_and_one_without_review_is_blocked(tool, hub):
    tool.remove("resolve")
    code, said = tool.run()
    assert code == 0 and tool.ran() == [review(tool)] and "no resolve command" in said
    tool.remove("review")
    code, said = tool.run()
    assert code == 3 and "no review command" in said


def test_the_worst_answer_is_the_answer_and_a_failed_resolve_does_not_stop_the_review(tool, hub):
    hub(pull(4, mergeable="CONFLICTING"))
    tool.answer("resolve", code=3)
    tool.answer("review", code=1)
    code, said = tool.run()
    assert code == 3 and tool.ran() == [resolve(tool, 4), review(tool)] and "exit 3" in said


def test_pull_requests_that_cannot_be_listed_do_not_stop_the_review(tool, hub, fake_gh):
    fake_gh.rule(r"^pr list", stderr="HTTP 502", code=1, first=True)
    code, said = tool.run()
    assert code == 3 and tool.ran() == [review(tool)] and "HTTP 502" in said


def test_without_write_access_nothing_runs(tool, fake_gh):
    """A review that may not set a status would be done again, and paid for again, every hour."""
    fake_gh.rule(r"^api user$", {"login": "octo"})
    fake_gh.rule(MAY, {"permission": "read", "role_name": "read"})
    for _ in range(2):
        code, said = tool.run()
        assert code == 3 and tool.ran() == [] and "write permission" in said
        assert "ended without finishing" not in said, "a blocked run still lets go of its lock"


def test_a_repo_that_now_has_another_origin_is_left_alone(tool, hub):
    code, said = tool.run("--slug", "acme/other")
    assert code == 2 and tool.ran() == [] and "acme/other" in said and "acme/widget" in said


def test_a_run_exits_at_once_while_the_last_one_is_going(tool, hub):
    tool.answer("review", sleep=60)
    first = tool.start()
    try:
        working = wait_for(tool.notes / "review.pid")
        began = time.monotonic()
        code, said = tool.run()
        assert code == 0 and str(first.pid) in said and "still going" in said
        assert time.monotonic() - began < 45 and len(tool.calls()) == 1
        os.kill(first.pid, signal.SIGKILL)  # the run is gone, and the review it started is not
        first.wait(10)
        code, said = tool.run()
        assert code == 0 and "still going" in said and len(tool.calls()) == 1
    finally:
        os.kill(working, signal.SIGKILL)
        first.kill()
        first.communicate()


def test_a_lock_left_by_a_dead_run_is_taken_over(tool, hub):
    gone = tool.start("--slug", "acme/other")  # any process that has ended
    gone.communicate(timeout=60)
    lock = hourly.lock_file("acme/widget")
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text(f"{gone.pid}\n")
    code, said = tool.run()
    assert code == 0 and tool.ran() == [review(tool)]
    assert f"(process {gone.pid}) ended without finishing" in said and lock.read_text() == ""


def test_stopping_the_run_stops_what_it_started(tool, hub):
    tool.answer("review", sleep=60)
    going = tool.start()
    working = wait_for(tool.notes / "review.pid", seconds=300)  # the review says it is going
    going.terminate()  # what launchd and systemd send
    said, _ = going.communicate(timeout=hourly.GRACE + 300)  # the bound only keeps a broken build from hanging
    assert (tool.notes / "review.told").exists(), "the review was told to stop, not left or killed outright"
    assert going.returncode == 3 and "stopped" in said
    with pytest.raises(ProcessLookupError):
        os.kill(working, 0)


def test_a_head_is_worked_on_once(tool, hub):
    """An unattended run must not spend on the same commit every hour."""
    hub(pull(4, mergeable="CONFLICTING"), pull(5, mergeable="CONFLICTING"), pull(6, mergeable="CONFLICTING"))
    records.add_pr_action("acme/widget", 4, HEAD, "blocked", note="could not finish it")
    records.add_resolution("acme/widget", 5, HEAD, "merge", reason="the push was refused")
    records.add_resolution("acme/widget", 6, "b" * 40, "merge")
    code, said = tool.run()
    assert code == 0 and tool.ran() == [resolve(tool, 6), review(tool)], said
