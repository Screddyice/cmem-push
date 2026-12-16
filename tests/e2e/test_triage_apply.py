"""triage --apply: close and hold verdicts are carried out, in full mode only, and nothing else is."""
import json

import pytest

from cmem_push import records
from fakes.model_fakes import fake_jev, fake_jury  # noqa: F401
from fakes.pr_fakes import pr_world  # noqa: F401

LINES = "".join(f"line {n}\n" for n in range(1, 31))
SLUG = "acme/widget"
EDIT = [("app.py", LINES.replace("line 1\n", "LINE ONE\n", 1))]
WRITES = r"^pr (comment|close|edit|merge)|^label |^api (?!graphql ).*(--method|-X) (POST|PATCH|PUT|DELETE)"


def says(verdict, why="because."):
    return {"verdict": "approve", "summary": f"{verdict}: {why}", "findings": []}


def choice(label):
    return {"verdict": {"choice": label, "confidence": 0.9, "probabilities": {label: 0.9, "x": 0.05}}}


@pytest.fixture
def world(pr_world, fake_jury, fake_jev):
    pr_world.repo.commit("app.py", LINES, "add app")
    pr_world.repo.git("push", "-q", "origin", "main")
    pr_world.jury, pr_world.jev = fake_jury, fake_jev
    return pr_world


def verdict(world, name, why="because."):
    world.jury.set(chain=["codex"], peers={"codex": says(name, why)})
    world.jev.set(answers=choice(name))


def allow(world):
    world.gh.rule(r"^pr comment \d+ --repo acme/widget --body-file -$", "", first=True)
    world.gh.rule(r"^pr close \d+ --repo acme/widget$", "", first=True)
    world.gh.rule(r"^api repos/acme/widget/issues/\d+/labels --method POST -f labels\[\]=hold$", [], first=True)


def triage(run_cli, world, *args):
    code, out, err = run_cli("triage", "--json", *args, cwd=world.repo.path)
    return code, (json.loads(out) if out.strip() else {}), err


def squash(world, *commit_args):
    world.repo.git("merge", "--squash", "-q", "pr-7")
    world.repo.git("commit", "-q", *commit_args)
    world.repo.git("push", "-q", "origin", "main")
    return world.repo.git("rev-parse", "HEAD")


def test_apply_without_write_permission_is_exit_3_before_any_model_is_asked(run_cli, world):
    world.pr(7, EDIT)
    world.publish(permission="read")
    verdict(world, "DECLINE")
    code, data, err = triage(run_cli, world, "--apply")
    assert code == 3 and "triage --apply needs write permission" in err and "maint has read" in err
    assert world.jury.calls() == [] and world.gh.calls(WRITES) == [] and records.pr_actions(SLUG) == []


def test_a_landed_pr_is_closed_with_one_comment_citing_the_commit_and_the_credit(run_cli, world):
    pr = world.pr(7, EDIT)
    commit = squash(world, "--author", "Maint <maint@example.invalid>", "-m",
                    "Shout line one\n\nCo-authored-by: Test <test@example.invalid>")
    world.publish()
    allow(world)
    verdict(world, "SUPERSEDED", "its change is on main already.")
    assert triage(run_cli, world)[0] == 0 and world.gh.calls(WRITES) == [], "the first run only reports"
    code, data, err = triage(run_cli, world, "--apply")
    assert code == 0, err
    comment, close = world.gh.calls(WRITES)
    assert comment["joined"].startswith("pr comment 7 ") and close["argv"] == ["pr", "close", "7", "--repo", SLUG]
    body = comment["stdin"]
    assert commit[:7] in body and "Shout line one" in body and "its change is on main already." in body
    assert "credited as a co-author" in body and "example.invalid" not in body, "no email address is posted"
    assert data["changed"] == ["closed #7"] and "closed #7" in err
    last = records.last_pr_action(SLUG, 7)
    assert (last["action"], last["verdict"], last["sha"]) == ("closed", "SUPERSEDED", pr["headRefOid"])
    assert commit[:7] in last["note"] and len(world.jury.calls("ask_peer")) == 1, "the verdict that stood was used"


def test_the_credit_line_says_exactly_what_the_commit_records(run_cli, world):
    world.pr(7, EDIT)
    squash(world, "--author", "Maint <maint@example.invalid>", "-m", "Shout line one")
    world.publish()
    allow(world)
    verdict(world, "SUPERSEDED")
    assert triage(run_cli, world, "--apply")[0] == 0
    body = world.gh.calls(r"^pr comment")[0]["stdin"]
    assert "names Maint as its author" in body and "You are not credited in it" in body
    world.pr(8, [("b.txt", "x\n")])
    world.repo.git("merge", "-q", "--no-ff", "-m", "Merge b", "pr-8")
    world.repo.git("push", "-q", "origin", "main")
    world.prs[7]["state"] = "CLOSED"
    world.publish()
    allow(world)
    assert triage(run_cli, world, "--apply")[0] == 0
    assert "Your own commits are on main" in world.gh.calls(r"^pr comment 8")[0]["stdin"]


def test_a_pr_replaced_by_another_open_pr_cites_it(run_cli, world):
    world.pr(3, EDIT + [("more.txt", "more\n")], title="Shout, and more")
    world.pr(7, EDIT)
    world.publish()
    allow(world)
    verdict(world, "SUPERSEDED", "the other one does the same and more. Overlaps #3.")
    code, data, _ = triage(run_cli, world, "--apply", "--pr", "7")
    assert code == 0 and data["changed"] == ["closed #7"]
    body = world.gh.calls(r"^pr comment 7")[0]["stdin"]
    assert "#3" in body and "Your commits are part of #3" in body
    assert world.gh.calls(r"^pr (comment|close) 3") == [], "the PR that stays is not touched"


def test_a_declined_pr_is_closed_with_the_reason_and_no_invented_citation(run_cli, world):
    world.pr(7, EDIT)
    world.publish()
    allow(world)
    verdict(world, "DECLINE", "it removes a guard the project relies on.")
    assert triage(run_cli, world, "--apply")[0] == 0
    body = world.gh.calls(r"^pr comment 7")[0]["stdin"]
    assert "it removes a guard the project relies on." in body and "No commit or pull request replaces it" in body
    assert "nothing of it was merged" in body.lower() and "--delete-branch" not in str(world.gh.calls())


def test_a_hold_verdict_adds_the_hold_label_and_the_pr_is_then_left_alone(run_cli, world):
    world.pr(7, EDIT)
    world.publish()
    allow(world)
    verdict(world, "HOLD", "waits for the release.")
    code, data, _ = triage(run_cli, world, "--apply")
    assert code == 0 and data["changed"] == ["held #7"]
    wrote, = world.gh.calls(WRITES)
    assert wrote["joined"] == "api repos/acme/widget/issues/7/labels --method POST -f labels[]=hold"
    last = records.last_pr_action(SLUG, 7)
    assert (last["action"], last["verdict"]) == ("held", "HOLD") and "waits for the release." in last["note"]
    code, data, _ = triage(run_cli, world, "--apply")
    assert code == 0 and data["prs"][0]["state"] == "held" and data["changed"] == [] and len(world.gh.calls(WRITES)) == 1


def test_land_finish_and_unsettled_verdicts_are_not_carried_out(run_cli, world):
    for number in (1, 2, 3):
        world.pr(number, [(f"f{number}.txt", "x\n")])
    world.publish()
    allow(world)
    verdict(world, "MERGE")
    assert triage(run_cli, world, "--apply", "--pr", "1")[0] == 0
    verdict(world, "REWORK")
    assert triage(run_cli, world, "--apply", "--pr", "2")[0] == 0
    world.jev.set(answers=choice("DECLINE"))
    code, data, err = triage(run_cli, world, "--apply", "--pr", "3")
    assert code == 0 and data["prs"][0]["verdict"] is None and world.gh.calls(WRITES) == []
    assert "left for stage" in triage(run_cli, world, "--apply", "--pr", "1")[2]
    assert "left for resolve" in triage(run_cli, world, "--apply", "--pr", "2")[2]


def test_a_close_that_failed_half_way_does_not_comment_twice(run_cli, world):
    world.pr(7, EDIT)
    world.publish()
    world.gh.rule(r"^pr comment 7 ", "", first=True)
    world.gh.rule(r"^pr close 7 ", stderr="HTTP 502", code=1, times=1, first=True)
    verdict(world, "DECLINE")
    code, data, err = triage(run_cli, world, "--apply")
    assert code == 3 and "#7 was not closed" in err and records.last_pr_action(SLUG, 7)["action"] == "triaged"
    posted = world.gh.calls(r"^pr comment 7")[0]["stdin"]
    world.comments(7, [{"author": "maint", "association": "OWNER", "body": posted}])
    world.publish()
    allow(world)
    code, data, _ = triage(run_cli, world, "--apply")
    assert code == 0 and data["changed"] == ["closed #7"] and len(world.gh.calls(r"^pr comment 7")) == 1
